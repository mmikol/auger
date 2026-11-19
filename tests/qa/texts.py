"""Where the words a user reads come from, for the QA tests: a careful reading of the source
instead of a search that drowns in false alarms.

    python_texts(path) -> [(line, text)]
        Every piece of text a Python file can show: string constants and the fixed parts of
        f-strings (a "{…}" stands where a value goes), without docstrings and without what is
        plainly not prose (SQL, identifiers, patterns, format strings).
    js_texts(path) -> [(line, text)]
        The same for a JavaScript file: quoted strings, template strings, and - inside html`...`
        templates - the text between tags and the values of the attributes a user sees or hears
        (label, title, placeholder, aria-label, alt ...). Class names, selectors, import paths,
        keys and other identifiers are left out.
    js_tokens(source) -> [(kind, line, value)]
        The lexer underneath: kind is "string", "template" (value: the list of its fixed parts),
        "regex", "comment" or "code".
    BANNED / banned(text) -> the banned words found in a text: analysis jargon, the words of another product,
        filler prose and "case" for an EDA. Formal operation terms (null, regex, outlier, std dev ...) are allowed.
    identity_words(text) -> only the words of another product (tests/qa/test_identity.py).
"""

from __future__ import annotations

import ast
import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
APP = REPO / "app"
STATIC = APP / "static"
VENDOR = STATIC / "vendor"
GAP = "{…}"  # stands for a value put into a text

# Formal data terms are the app's vocabulary now (null, regex, outlier, std dev, query, schema, node, dataframe ...): they are
# allowed. What stays out: talk that belongs to an analysis the app does not make, the words of another product, filler prose,
# and "case" for the user's unit of work (it is an EDA).
JARGON = ("tuple", "cardinality", "predicate", "p-value", "significant", "standard error", "simpson", "blend")
IDENTITY = ("palantir", "foundry", "contour", "pipeline builder", "code workbook", "blueprint", "board", "path")
FILLER = (
    "simply", "just", "please", "easily", "basically", "actually", "obviously", "of course", "note that", "keep in mind", "feel free",
    "in order to", "you may want", "you might want", "we recommend", "we suggest", "don't worry", "no worries", "let's", "sorry", "oops",
)  # fmt: skip
UNIT = ("case",)  # the user's unit of work is an EDA
BANNED_WORDS = (*JARGON, *IDENTITY, *FILLER, *UNIT)
# "case" as a formal term: the case of letters, CASE WHEN, case sensitive
_FORMAL_CASE = re.compile(
    r"\b(?:upper|lower|title|sentence|snake|camel|kebab|proper|change|trim /)[ -]?case\b"
    r"|\bcase[ -](?:when|sensitive|insensitive|unchanged|statement)\b",
    re.I,
)


def _forms(word: str) -> str:
    """The word with its plural and verb endings: query, queries, queried, querying; node, nodes."""
    if word.endswith("y"):
        return re.escape(word[:-1]) + "(?:y|ies|ied|ying)"
    return re.escape(word) + "(?:s|es|ed|ing)?"


def _finder(words: tuple[str, ...]) -> re.Pattern:
    return re.compile(r"(?<!\w)(" + "|".join(_forms(word) for word in words) + r")(?!\w)", re.I)


BANNED = _finder(BANNED_WORDS)
_IDENTITY = _finder(IDENTITY)
RAW_DATABASE = re.compile(
    r"\b(Binder|Catalog|Parser|Conversion|Invalid Input|Out of Range|Constraint|IO|Internal|Not implemented|Serialization|Dependency) Error\b"
    r"|duckdb\.|Traceback|LINE \d+:|\^\^\^|\bat or near\b",
)

_SQL = re.compile(
    r"\b(SELECT|FROM|WHERE|GROUP BY|ORDER BY|PARTITION BY|CASE|WHEN|THEN|ELSE|END|CAST|TRY_CAST|COALESCE|NULLS|IS NULL|IS NOT NULL|IS DISTINCT"
    r"|AS|OVER|FILTER|UNION|EXCEPT|JOIN|USING|DESCRIBE|CREATE|DROP|ALTER|INSERT|UPDATE|DELETE|COPY|SET|DISTINCT|AND|OR|NOT|IN|LIKE|ILIKE"
    r"|BETWEEN|LIMIT|OFFSET|VALUES|WITH|EXCLUDE|REPLACE|TABLE|VIEW|COLUMN|COMMENT|PRAGMA|ATTACH|DETACH|CHECKPOINT|TIMESTAMP|DATE|VARCHAR"
    r"|BIGINT|DOUBLE|BOOLEAN|TRUE|FALSE|NULL|ASC|DESC|ON|BY|ALL|ANY|LATERAL|UNNEST|QUALIFY|HAVING|INTERVAL|ROWS|RANGE|PRECEDING|FOLLOWING)\b"
)
_PROSE = re.compile(r"[A-Za-z][a-z']*[,.:;]? [a-z']{2,}|^[A-Z][a-z]{2,}[.!?]?$")


def banned(text: str) -> list[str]:
    return sorted({found.lower() for found in BANNED.findall(_FORMAL_CASE.sub(" ", text))})


def identity_words(text: str) -> list[str]:
    """The words of another product in a text (IDENTITY): never on screen, whatever else is allowed."""
    return sorted({found.lower() for found in _IDENTITY.findall(text)})


def is_prose(text: str) -> bool:
    """Something a person could read as words: two words in a row, or one capitalised word."""
    return bool(_PROSE.search(text.strip()))


def looks_like_sql(text: str) -> bool:
    """Text made for the database, told by its capital keywords (prose never shouts them): two
    of them, or one in a text that has no sentence around it."""
    words = _SQL.findall(text)
    if len(words) >= 2:
        return True
    rest = _SQL.sub(" ", text)
    return bool(words) and not re.search(r"[a-z]{3,} [a-z]{2,} [a-z]{2,}", rest)


# ---------------------------------------------------------------- Python


def _docstrings(tree: ast.AST) -> set[int]:
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) and isinstance(first.value.value, str):
                found.add(id(first.value))
    return found


def _not_shown(tree: ast.AST) -> set[int]:
    """Strings that only the code or the log reads: arguments of log calls, of re.compile, of
    getattr / isinstance and of comparisons, dictionary look-ups and keys."""
    hidden: set[int] = set()

    def hide(node: ast.AST | None) -> None:
        for inner in ast.walk(node) if node is not None else ():
            hidden.add(id(inner))

    for node in ast.walk(tree):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):  # "Case" as the type a function gives back
            hide(node.returns)
            for arg in (*node.args.posonlyargs, *node.args.args, *node.args.kwonlyargs):
                hide(arg.annotation)
        elif isinstance(node, ast.AnnAssign):
            hide(node.annotation)
        if isinstance(node, ast.Call):
            name = node.func.attr if isinstance(node.func, ast.Attribute) else getattr(node.func, "id", "")
            owner = getattr(node.func.value, "id", "") if isinstance(node.func, ast.Attribute) else ""
            if isinstance(node.func, ast.Attribute) and name == "split":  # "a b c".split(): a list of keys
                hide(node.func.value)
            if owner in ("log", "logging", "re") or name in ("getLogger", "getattr", "hasattr", "setattr", "compile", "strptime", "strftime", "get", "pop", "encode", "decode", "startswith", "endswith"):  # fmt: skip
                for arg in node.args:
                    hide(arg)
        elif isinstance(node, ast.Subscript):
            hide(node.slice)
        elif isinstance(node, ast.Compare):
            for side in (node.left, *node.comparators):
                if isinstance(side, (ast.Constant, ast.Tuple, ast.List, ast.Set)):
                    hide(side)
        elif isinstance(node, ast.Dict):
            for key in node.keys:
                hide(key)
    return hidden


def python_pieces(path: Path) -> list[tuple[int, str]]:
    """Every string of a Python file that is not a docstring: (line, text), f-strings whole with GAP for values."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skip = _docstrings(tree) | _not_shown(tree)
    inside: set[int] = set()
    found: list[tuple[int, str]] = []
    for node in ast.walk(tree):
        if id(node) in skip:
            continue
        if isinstance(node, ast.JoinedStr):
            parts = []
            for value in node.values:
                inside.add(id(value))
                parts.append(value.value if isinstance(value, ast.Constant) and isinstance(value.value, str) else GAP)
            found.append((node.lineno, "".join(parts)))
        elif isinstance(node, ast.Constant) and isinstance(node.value, str) and id(node) not in inside:
            found.append((node.lineno, node.value))
    return sorted(found)


def looks_like_python(text: str) -> bool:
    """Python the code view writes or quotes (app/codegen.py, app/pyrun.py): the function every
    block defines, or a call into the database module. Code the user reads as code, not prose."""
    return "def node(" in text or text.lstrip().startswith("duckdb.execute(") or "os.path." in text


def python_texts(path: Path) -> list[tuple[int, str]]:
    return [(line, text) for line, text in python_pieces(path) if is_prose(text) and not looks_like_sql(text) and not looks_like_python(text)]


# ---------------------------------------------------------------- JavaScript

_REGEX_AFTER = set("(,=:[!&|?{};+-*%<>~^")
_REGEX_AFTER_WORDS = {"return", "typeof", "case", "in", "of", "delete", "void", "throw", "new", "else", "do", "yield", "await"}
_WORD = re.compile(r"[A-Za-z_$][\w$]*")


def js_tokens(source: str) -> list[tuple[str, int, object]]:
    """A lexer for the JavaScript this app is written in: enough to tell strings, template strings,
    regular expressions and comments from code, with ${...} inside templates read as code again."""
    tokens: list[tuple[str, int, object]] = []
    i, line, size = 0, 1, len(source)
    last = ""  # the last thing of weight before here: a punctuation character or a word
    stack: list[list] = []  # open templates: [parts, depth of braces inside the open ${, line]

    def text_until(quote: str, start: int) -> tuple[str, int]:
        out, j = [], start
        while j < size and source[j] != quote:
            if source[j] == "\\" and j + 1 < size:
                follower = source[j + 1]
                out.append({"n": "\n", "t": "\t"}.get(follower, follower if follower != "\n" else ""))
                j += 2
            else:
                out.append(source[j])
                j += 1
        return "".join(out), j + 1

    def template_part(start: int) -> tuple[str, int, bool]:
        """Text of a template from `start` to its end or its next ${ : (text, next position, ended)."""
        out, j = [], start
        while j < size:
            ch = source[j]
            if ch == "\\" and j + 1 < size:
                out.append(source[j + 1])
                j += 2
            elif ch == "`":
                return "".join(out), j + 1, True
            elif ch == "$" and source[j + 1 : j + 2] == "{":
                return "".join(out), j + 2, False
            else:
                out.append(ch)
                j += 1
        return "".join(out), j, True

    while i < size:
        ch = source[i]
        if ch == "\n":
            line += 1
            i += 1
        elif ch in " \t\r":
            i += 1
        elif source.startswith("//", i):
            end = source.find("\n", i)
            end = size if end < 0 else end
            tokens.append(("comment", line, source[i:end]))
            i = end
        elif source.startswith("/*", i):
            end = source.find("*/", i + 2)
            end = size if end < 0 else end + 2
            tokens.append(("comment", line, source[i:end]))
            line += source.count("\n", i, end)
            i = end
        elif ch in "'\"":
            value, end = text_until(ch, i + 1)
            tokens.append(("string", line, value))
            line += source.count("\n", i, end)
            i, last = end, "str"
        elif ch == "`":
            part, end, ended = template_part(i + 1)
            start_line = line
            line += source.count("\n", i, end)
            i = end
            if ended:
                tokens.append(("template", start_line, [part]))
                last = "str"
            else:
                stack.append([[part], 0, start_line])
                last = "("
        elif ch == "{" and stack:
            stack[-1][1] += 1
            i, last = i + 1, "{"
        elif ch == "}" and stack:
            if stack[-1][1] == 0:  # the end of a ${...}: the template goes on
                part, end, ended = template_part(i + 1)
                line += source.count("\n", i, end)
                i = end
                stack[-1][0].append(part)
                if ended:
                    parts, _, start_line = stack.pop()
                    tokens.append(("template", start_line, parts))
                    last = "str"
                else:
                    last = "("
            else:
                stack[-1][1] -= 1
                i, last = i + 1, "}"
        elif ch == "/" and (last in _REGEX_AFTER or last in _REGEX_AFTER_WORDS or last == ""):
            j, in_class = i + 1, False
            while j < size and (source[j] != "/" or in_class) and source[j] != "\n":
                if source[j] == "\\":
                    j += 1
                elif source[j] == "[":
                    in_class = True
                elif source[j] == "]":
                    in_class = False
                j += 1
            j += 1
            while j < size and source[j].isalpha():
                j += 1
            tokens.append(("regex", line, source[i:j]))
            i, last = j, "str"
        else:
            word = _WORD.match(source, i)
            if word:
                tokens.append(("code", line, word.group()))
                i, last = word.end(), word.group()
            else:
                tokens.append(("code", line, ch))
                i, last = i + 1, ch
    return tokens


_TAG = re.compile(r"<(?:[^<>\"'" + GAP[0] + r"]|\"[^\"]*\"|'[^']*'|" + re.escape(GAP) + r")*>", re.S)
_SHOWN_ATTRIBUTE = re.compile(
    r"(?<![\w-])(label|title|placeholder|aria-label|aria-description|alt|hint|help|caption|tooltip|text|empty|message|heading|subtitle|kicker)"
    r"\s*=\s*(\"[^\"]*\"|'[^']*')",
    re.S,
)
_IDENTIFIER = re.compile(r"[\w$.:/#\[\]=\"'()*>~+,^|@-]+")  # one run without a space: a key, a path, a selector


def _markup_texts(text: str) -> list[str]:
    """What an html`...` template shows: the text between its tags and its visible attributes."""
    shown = [value[1:-1] for _, value in _SHOWN_ATTRIBUTE.findall(text)]
    between = _TAG.sub("\n", text)
    shown += [" ".join(piece.split()) for piece in between.split("\n")]
    return [piece for piece in shown if piece.strip(" " + GAP)]


def _class_list(text: str) -> bool:
    """A list of CSS classes or of keys: lowercase tokens with a dash, an underscore or a digit, or very short ones."""
    words = text.split()
    return all(re.fullmatch(r"[a-z0-9_-]+", word) for word in words) and any(re.search(r"[-_0-9]", word) for word in words)


def js_pieces(path: Path) -> list[tuple[int, str, bool]]:
    """Every string and template of a JavaScript file as text: (line, text, shown). A template
    that holds markup gives its shown pieces (shown = True: they are on the page as they stand);
    any other gives its text with GAP for values."""
    tokens = js_tokens(path.read_text(encoding="utf-8"))
    found: list[tuple[int, str, bool]] = []
    for at, (kind, line, value) in enumerate(tokens):
        before = [token[2] for token in tokens[max(0, at - 3) : at] if token[0] == "code"]
        if kind == "string":
            if before[-1:] == ["from"] or before[-2:] == ["import", "("] or before[-1:] == ["import"]:
                continue  # a module path
            found.append((line, value, False))
        elif kind == "template":
            text = GAP.join(value)
            if "<" in text and re.search(r"<[A-Za-z/$" + GAP[0] + "]", text):
                found += [(line, piece, True) for piece in _markup_texts(text)]
            else:
                found.append((line, text, False))
    return found


def js_texts(path: Path) -> list[tuple[int, str]]:
    out = []
    for line, text, shown in js_pieces(path):
        clean = " ".join(text.split())
        if shown:  # on the page as it stands: any word counts, also a single one
            if re.search(r"[A-Za-z]{2,}", clean.replace(GAP, " ")):
                out.append((line, clean))
        elif is_prose(clean) and not _class_list(clean) and (not _IDENTIFIER.fullmatch(clean) or re.fullmatch(r"[A-Z][a-z]+", clean)):
            out.append((line, clean))
    return out


def app_python() -> list[Path]:
    return sorted(path for path in APP.rglob("*.py") if "__pycache__" not in path.parts)


def app_js() -> list[Path]:
    return sorted(path for path in (STATIC / "js").rglob("*.js"))
