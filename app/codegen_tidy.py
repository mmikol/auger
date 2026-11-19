"""Generated pandas that reads like code a person writes (agent codetidy, SPEC 46).

A Map cell is `def node(...)`: its origin comment, the imports it needs, the operation, `return`.
The helpers the operation calls come after the function, at the top level of the cell, each once.
Python looks a name up when the function runs, not when it is written, so the cell runs on its
own: the worker (and script.py) runs the whole cell, then calls `node`. A helper that reads a
module the function imports gets that import inside itself. A helper stays inside `node`, above
the operation, only when it reads a name that `node` itself makes (none of the app's helpers do;
tests/qa/test_code_tidy.py checks every op and kind).

script.py writes each helper that the blocks share once, in one block above the first table; a
block keeps only the helpers that are its own (a helper whose text differs from block to block,
such as a reader made from one column's settings, or one whose name a block of the user's own
defines).

Helpers are short and written only when used: a column's text is written for its type
(`text_code`), so a key of text, numbers or dates needs no helper at all.

    cell(header, said, imports, helpers, lines) -> str      a cell in this layout
    helper_lines(code) -> int                               lines of helpers above the operation
    parts(code) -> (own, [(names, text)...])                a cell cut into its function and the helpers after it
    shared(codes, avoid=()) -> (block, codes)               script.py: the helpers the cells share, written once
    text_code(sql_type, ref) -> str | None                  a column as DuckDB writes it as text (None: no short form)
    scalar_text(sql_type) -> str | None                     a function that writes one value so (None: no short form)
    JOIN_KEY, LOOSE, KEY_IDS, ITEMS_OF                      the helpers of the kinds of table
"""

from __future__ import annotations

import ast
import builtins
import re
import symtable

_IN = " " * 4
_GIVEN = {"pd", "np", "pa"}  # what every cell and script.py has at the top (app/pyworker.py, the head of script.py)
_BUILTINS = set(dir(builtins))


# ---------------------------------------------------------------- one cell


def _statements(text: str) -> list[ast.stmt] | None:
    try:
        return ast.parse(text).body
    except SyntaxError:
        return None


def _is_import(text: str) -> bool:
    body = _statements(text)
    return bool(body) and all(isinstance(item, (ast.Import, ast.ImportFrom)) for item in body)


def _bound(text: str) -> set[str]:
    """The names a piece of top-level code binds: its functions, classes, assignments and imports."""
    names: set[str] = set()
    for item in _statements(text) or []:
        if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            names.add(item.name)
        elif isinstance(item, (ast.Import, ast.ImportFrom)):
            names.update((alias.asname or alias.name).split(".")[0] for alias in item.names)
        elif isinstance(item, (ast.Assign, ast.AnnAssign, ast.AugAssign)):
            targets = item.targets if isinstance(item, ast.Assign) else [item.target]
            names.update(node.id for target in targets for node in ast.walk(target) if isinstance(node, ast.Name))
    return names


def _free(text: str) -> set[str]:
    """The names a piece of top-level code reads from outside itself (builtins aside)."""
    try:
        table = symtable.symtable(text, "helper", "exec")
    except SyntaxError:
        return set()
    read: set[str] = set()

    def walk(scope: symtable.SymbolTable) -> None:
        for symbol in scope.get_symbols():
            if symbol.is_referenced() and symbol.is_global():
                read.add(symbol.get_name())
        for child in scope.get_children():
            walk(child)

    walk(table)
    return read - _bound(text) - _BUILTINS


def _with_imports(text: str, imports: list[str]) -> str:
    """The helper with these import lines at the start of each of its functions that reads them (at
    its top when a statement outside its functions reads them)."""
    if not imports:
        return text
    lines = text.split("\n")
    body = _statements(text) or []
    on_top: list[str] = []
    for item in reversed(body):
        reads = _free(ast.get_source_segment(text, item) or "")
        wanted = [line for line in imports if _bound(line) & reads]
        if not wanted:
            continue
        if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) or not item.body:
            on_top += [line for line in wanted if line not in on_top]
            continue
        first = item.body[0]
        docstring = isinstance(first, ast.Expr) and isinstance(getattr(first, "value", None), ast.Constant) and isinstance(first.value.value, str)
        indent = " " * first.col_offset
        at = first.end_lineno if docstring else first.lineno - 1
        lines[at:at] = [indent + line for line in wanted] + ([""] if len(item.body) > 1 or not docstring else [])
    return "\n".join([*on_top, *([""] if on_top else []), *lines])


def cell(header: str, said: str, imports: list[str], helpers: list[str], lines: list[str]) -> str:
    """A cell: `header` (def node(...):), the origin comment, the imports, the operation; then the
    helpers at the top level. `helpers` are whole texts (a def, or an import line, which joins the
    imports); `lines` the operation, ending with its return."""
    imports = list(dict.fromkeys(imports))
    texts: list[str] = []
    for text in helpers:
        if _is_import(text):
            imports += [line for line in text.splitlines() if line.strip() and line not in imports]
        elif text not in texts:
            texts.append(text)
    imported = {name: line for line in imports for name in _bound(line)}
    inside: set[str] = set()  # helpers that read a name only `node` makes stay in it, and so do the helpers that read them
    while True:
        seen = _GIVEN | set(imported) | {name for text in texts if text not in inside for name in _bound(text)}
        more = {text for text in texts if text not in inside and _free(text) - seen}
        if not more:
            break
        inside |= more
    rest = [said]
    for text in texts:
        if text in inside:
            rest += text.splitlines()
    rest += lines
    reads = _free(header + "\n" + "\n".join(_IN + line if line else "" for line in rest) + "\n")
    body = [said, *(line for line in imports if _bound(line) & reads), *rest[1:]]  # an import only a helper below reads moves into it
    code = header + "\n" + "\n".join(_IN + line if line else "" for line in body) + "\n"
    after = [_with_imports(text, [imported[name] for name in sorted(_free(text) & set(imported), key=list(imported).index)]) for text in texts if text not in inside]
    if after:
        code += "\n\n" + "\n\n\n".join(text.rstrip() for text in after) + "\n"
    return code


def helper_lines(code: str) -> int:
    """How many lines of helpers (functions written before the operation, in the function or above
    it) a cell has before its operation: 0 in this layout."""
    body = _statements(code)
    if body is None:
        return 0
    first = next((place for place, item in enumerate(body) if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))), None)
    if first is None:
        return 0
    count = sum(item.end_lineno - item.lineno + 1 for item in body[:first] if not isinstance(item, (ast.Import, ast.ImportFrom)))
    for item in body[first].body:
        if isinstance(item, (ast.Import, ast.ImportFrom)):
            continue
        if isinstance(item, ast.Expr) and isinstance(getattr(item, "value", None), ast.Constant):
            continue
        if not isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
            break
        count += item.end_lineno - item.lineno + 1
    return count


# ---------------------------------------------------------------- script.py: the helpers once


def parts(code: str) -> tuple[str, list[tuple[set[str], str]]]:
    """(the cell up to the end of its first function, [(names it binds, text) of each statement after it])."""
    body = _statements(code)
    first = next((place for place, item in enumerate(body or []) if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))), None)
    if body is None or first is None:
        return code, []
    lines = code.split("\n")
    own = "\n".join(lines[: body[first].end_lineno]).rstrip() + "\n"
    chunks = []
    for item in body[first + 1 :]:
        start = min([item.lineno] + [decorator.lineno for decorator in getattr(item, "decorator_list", [])])
        text = "\n".join(lines[start - 1 : item.end_lineno])
        chunks.append((_bound(text), text))
    return own, chunks


def shared(codes: list[str | None], avoid: set[str] | frozenset[str] = frozenset()) -> tuple[str, list[str | None]]:
    """(the helpers the cells share, each once; the cells without them). A code that is None is
    left alone (code the user wrote). A helper is shared when every cell that has it has the same
    text, none of its names is in `avoid` (names the user's own code or the script defines), and
    every helper it reads is shared too; the others stay in their cells."""
    split = [parts(code) if code is not None else None for code in codes]
    texts: dict[str, set[str]] = {}
    for item in split:
        for names, text in item[1] if item else []:
            for name in names:
                texts.setdefault(name, set()).add(text)
    chunks = list(dict.fromkeys(text for item in split if item for _, text in item[1]))
    chosen = {text for text in chunks if _bound(text) and all(len(texts[name]) == 1 and name not in avoid for name in _bound(text))}
    while True:  # a shared helper may read only shared helpers (or what every cell has)
        dropped = {text for text in chosen if any(name in texts and next(iter(texts[name])) not in chosen for name in _free(text))}
        if not dropped:
            break
        chosen -= dropped
    block = "\n\n\n".join(text.rstrip() for text in chunks if text in chosen)
    out: list[str | None] = []
    for code, item in zip(codes, split):
        if item is None or not any(text in chosen for _, text in item[1]):
            out.append(code)
            continue
        own, rest = item[0], [text for _, text in item[1] if text not in chosen]
        out.append(own + ("\n\n" + "\n\n\n".join(text.rstrip() for text in rest) + "\n" if rest else ""))
    return block, out


def names_of(code: str) -> set[str]:
    """The names a cell binds at its top level (its function and its helpers)."""
    return _bound(code)


def tuck(code: str, names: set[str]) -> str:
    """The cell with the helpers that bind any of `names` written inside its function again, after
    its comment (so they cannot replace a name of the same spelling that other code uses)."""
    own, chunks = parts(code)
    inner = [text for bound, text in chunks if bound & names]
    if not inner:
        return code
    body = _statements(own) or []
    function = body[-1] if body and isinstance(body[-1], (ast.FunctionDef, ast.AsyncFunctionDef)) else None
    if function is None:
        return code
    lines = own.rstrip("\n").split("\n")
    at = function.body[0].lineno - 1  # before the first statement; the origin comment above it stays first
    lines[at:at] = [_IN + line if line else "" for text in inner for line in text.split("\n")]
    rest = [text for bound, text in chunks if not bound & names]
    return "\n".join(lines) + "\n" + ("\n\n" + "\n\n\n".join(text.rstrip() for text in rest) + "\n" if rest else "")


def script_helpers(walked: list[tuple]) -> tuple[str, list[tuple], set[str]]:
    """script.py (app/codegen_pandas_script.py): (the helpers the blocks share, written once; the
    tables with their entries' code without them; every name a helper binds at the top of the file,
    which a table's variable or a step's function must not take). `walked`: (id, node, base entry,
    step entries) per table. Code the user wrote ("how" python) is left as it is, and a helper whose
    name it also binds stays inside the function of its cell."""
    from app import arrange

    entries = [entry for _, _, base, steps in walked for entry in (base, *steps)]
    theirs = set().union(*(names_of(entry["code"]) for entry in entries if entry.get("how") == "python"))
    codes: list[str | None] = []
    for entry in entries:
        code = entry["code"] if entry.get("how") != "python" else None
        if code is not None and theirs:
            code = tuck(code, theirs)
        codes.append(code)
    block, codes = shared(codes, theirs | arrange._script_names() | {"result", "os", "sys"})
    names = {name for code in codes if code is not None for bound, _ in parts(code)[1] for name in bound} | _bound(block)
    changed = iter(codes)
    out = []
    for one, node, base, steps in walked:
        new = []
        for entry in (base, *steps):
            code = next(changed)
            new.append(entry if code is None or code == entry["code"] else {**entry, "code": code})
        out.append((one, node, new[0], new[1:]))
    return block, out, names


# ---------------------------------------------------------------- a value as DuckDB writes it as text


_WHOLE = re.compile(r"^U?(?:TINY|SMALL|BIG|HUGE)?INT(?:EGER)?$")


def text_code(sql_type: str, ref: str) -> str | None:
    """`ref` (a Series of this DuckDB type) as the text DuckDB writes for it (CAST ... AS VARCHAR),
    in plain pandas; None for a type that needs the general helper (lists, records, ...)."""
    kind = sql_type.upper()
    if kind == "VARCHAR":
        return ref
    if _WHOLE.match(kind) or kind == "DATE" or kind.startswith("DECIMAL"):
        return f'{ref}.astype("string[pyarrow]")'
    if kind == "DOUBLE":  # the shortest text that reads back as the same number: 2.5, 3.0, 1e-05, 1e+20
        return f'{ref}.map(repr, na_action="ignore").astype("string[pyarrow]")'
    if kind == "BOOLEAN":
        return f'{ref}.map({{True: "true", False: "false"}}).astype("string[pyarrow]")'
    if kind == "TIMESTAMP":
        return f"moment_text({ref})"
    return None


def scalar_text(sql_type: str) -> str | None:
    """A function that writes one value of this type as DuckDB writes it as text; None when there
    is no short one."""
    kind = sql_type.upper()
    if kind in ("VARCHAR", "DATE") or _WHOLE.match(kind) or kind.startswith("DECIMAL"):
        return "str"
    if kind == "DOUBLE":
        return "repr"
    if kind == "BOOLEAN":
        return '{True: "true", False: "false"}.get'
    return None


MOMENT_TEXT = '''def moment_text(moments):
    """Date-times written as DuckDB writes them: 2026-03-16 23:10:23, and 23:10:23.5 for half a second."""
    return moments.map(lambda t: t.isoformat(sep=" ").rstrip("0").rstrip(".") if t.microsecond else t.isoformat(sep=" "), na_action="ignore").astype("string[pyarrow]")'''

JOIN_KEY = '''def join_key(text):
    """The text a join compares; blank text is no key, so it matches nothing."""
    text = text.astype("string[pyarrow]")
    return text.mask(text.str.strip(" \\t\\n\\r\\xa0") == "")'''

LOOSE = '''def loose(text):
    """Text compared loosely: lower case without spaces or punctuation ("Gent, BE" = "gent-be"); a decimal
    point between digits and the minus of a number stay; a whole number loses its .0."""
    import re

    marks = r"[\\x00-\\x2f\\x3a-\\x40\\x5b-\\x60\\x7b-\\x7f\\xa0\\xad\\u2000-\\u206f\\u3000\\ufeff]+"
    kept = r"^[ \\t\\n\\f\\r\\xa0]*(-\\d+(?:\\.\\d+)?)[ \\t\\n\\f\\r\\xa0]*$|(\\d+(?:\\.\\d+)+)|" + marks

    def squash(one):
        squashed = re.sub(kept, lambda found: (found[1] or "") + (found[2] or ""), one.lower())
        return re.sub(r"^(-?\\d+)\\.0+$", r"\\1", squashed) or one.strip(" \\t\\n\\r\\xa0")

    return text.map(squash, na_action="ignore")'''

KEY_IDS = '''def key_ids(*keys, tail=None):
    """The identity Auger gives a row made from a group: the md5 of its key texts ("n" for a blank)."""
    import hashlib

    texts = pd.concat([("v" + key).fillna("n") for key in keys] + ([tail] if tail is not None else []), axis=1)
    return [hashlib.md5("\\x1f".join(row).encode()).hexdigest() for row in texts.astype(object).itertuples(index=False)]'''

AS_JSON = '''def as_json(value):
    """A value as DuckDB's to_json writes it: a record or a map as an object, a list as an array, a
    number as 2.0, 0.00001, 1e-7 or 1e21, a date or a date-time as its text."""
    import datetime
    import decimal
    import json

    if value is None or value is pd.NA:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, (float, decimal.Decimal)):
        number = decimal.Decimal(repr(float(value)))
        if not number.is_finite():
            return "NaN" if number.is_nan() else "Infinity" if number > 0 else "-Infinity"
        if -7 < number.adjusted() < 21:
            text = format(number, "f")
            return text if "." in text else text + ".0"
        digits = "".join(map(str, number.as_tuple().digits))
        return ("-" if number < 0 else "") + digits[0] + ("." + digits[1:] if len(digits) > 1 else "") + f"e{number.adjusted()}"
    if isinstance(value, datetime.datetime):
        return json.dumps(value.isoformat(sep=" ").rstrip("0").rstrip(".") if value.microsecond else value.isoformat(sep=" "))
    if isinstance(value, (datetime.date, str)):
        return json.dumps(str(value), ensure_ascii=False)
    if isinstance(value, dict):
        return "{" + ",".join(json.dumps(str(key), ensure_ascii=False) + ":" + as_json(item) for key, item in value.items()) + "}"
    return "[" + ",".join(as_json(item) for item in value) + "]"'''

_JSON_LEAVES = {"VARCHAR", "BOOLEAN", "TINYINT", "SMALLINT", "INTEGER", "BIGINT", "UTINYINT", "USMALLINT", "UINTEGER", "UBIGINT", "DOUBLE", "DATE", "TIMESTAMP"}


def plain_json(tree: tuple) -> str | None:
    """None when every value inside a type (cf._type_tree) is one `as_json` writes as DuckDB does;
    else the name of the first type inside it that it does not (FLOAT, HUGEINT, INTERVAL, BLOB, a
    MAP inside another value ...)."""
    kind, inner = tree
    if kind == "LIST":
        return plain_json(inner)
    if kind == "STRUCT":
        return next((found for found in (plain_json(part) for _, part in inner) if found), None)
    return None if kind in _JSON_LEAVES or kind == "DECIMAL" else kind


ITEMS_OF = '''def items_of(cell):
    """The items of a JSON list, each as text (a list or a record inside it as JSON); None for no list."""
    import json

    try:
        found = json.loads(cell)
    except (TypeError, ValueError):
        return None
    if not isinstance(found, list):
        return None
    return [item if isinstance(item, str) or item is None else json.dumps(item, separators=(",", ":"), ensure_ascii=False) for item in found]'''
