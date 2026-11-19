"""QA: the code and the folder are tidy. No TODO / FIXME, no debug prints, no code left in
comments anywhere under app/; every JavaScript file parses (node --check); and the ignore files
keep data, caches and working notes out of git and out of the container image."""

from __future__ import annotations

import ast
import io
import re
import subprocess
import tokenize
from concurrent.futures import ThreadPoolExecutor
from fnmatch import fnmatch
from pathlib import Path

import pytest

from tests.qa import texts
from tests.qa.texts import APP, REPO, STATIC, VENDOR

MARKS = re.compile(r"\b(TODO|FIXME|XXX|HACK|TBD)\b|(?i:(?:#|//|/\*|<!--)\s*(?:todo|fixme|to do)\b)")  # a variable called todo is not a mark
PRAGMA = re.compile(r"^(noqa|fmt:|type:|pragma:|pylint:|ruff:|isort:|mypy:)")


def ours(*endings: str) -> list[Path]:
    return sorted(
        path for path in APP.rglob("*")
        if path.is_file() and "__pycache__" not in path.parts and VENDOR not in path.parents and path.suffix in endings
    )  # fmt: skip


def python_comments(source: str) -> list[tuple[int, str]]:
    return [(token.start[0], token.string[1:].strip()) for token in tokenize.generate_tokens(io.StringIO(source).readline) if token.type == tokenize.COMMENT]


def known_names(tree: ast.AST) -> set[str]:
    """Every name the code of a file uses: variables, arguments, attributes, functions, imports."""
    names = set(dir(__builtins__)) | {"self", "cls"}
    for node in ast.walk(tree):
        if isinstance(node, ast.Name):
            names.add(node.id)
        elif isinstance(node, ast.arg):
            names.add(node.arg)
        elif isinstance(node, ast.Attribute):
            names.add(node.attr)
        elif isinstance(node, (ast.FunctionDef, ast.ClassDef)):
            names.add(node.name)
        elif isinstance(node, ast.alias):
            names.add((node.asname or node.name).split(".")[0])
    return names


def is_python_code(comment: str, known: set[str] | None = None) -> bool:
    """Whether a comment is a line of Python that was switched off, not a sentence about the code
    (or a formula: with `known`, the names of the file's code, every name in it must be one of them)."""
    text = comment.strip()
    if not text or PRAGMA.match(text):
        return False
    for candidate in (text, text + " pass", text + "\n    pass"):
        try:
            tree = ast.parse(candidate)
        except SyntaxError:
            continue
        if known is not None and not {node.id for node in ast.walk(tree) if isinstance(node, ast.Name)} <= known:
            return False
        if len(tree.body) != 1:
            return True  # several statements on one line: a; b
        node = tree.body[0]
        if isinstance(node, (ast.Import, ast.ImportFrom, ast.Return, ast.Raise, ast.Assert, ast.Delete, ast.AugAssign, ast.FunctionDef, ast.ClassDef,
                             ast.For, ast.While, ast.If, ast.With, ast.Try, ast.Assign)):  # fmt: skip
            return True
        if isinstance(node, ast.Expr) and isinstance(node.value, ast.Call):
            call = node.value
            return isinstance(call.func, ast.Attribute) or bool(call.keywords) or any(not isinstance(arg, ast.Name) for arg in call.args)
        return False
    return False


def js_comments(source: str) -> list[tuple[int, str]]:
    """The comments of a JavaScript file below its heading: the block of comments a file opens with
    describes it, with examples of use that are code on purpose."""
    out, heading = [], True
    for kind, line, value in texts.js_tokens(source):
        heading = heading and kind == "comment"
        if kind == "comment" and not heading:
            body = str(value)
            if body.startswith("//"):
                out.append((line, body[2:].strip()))
            else:
                out += [(line + offset, part.strip(" *\t")) for offset, part in enumerate(body[2:-2].split("\n"))]
    return out


JS_CODE = re.compile(
    r"^(?:(?:const|let|var)\s+[\w${\[]|return\b.*;$|import\s.+\sfrom\s|export\s+(?:const|function|default)\b|function\s+\w+\s*\(|"
    r"(?:if|for|while|switch)\s*\(.*\)\s*\{?$|\}\s*(?:else\b.*)?$|[\w.$\]\[]+\s*=\s*[^=].*;$|[\w.$]+\(.*\);$|console\.|debugger\b)"
)


def is_js_code(comment: str) -> bool:
    return bool(JS_CODE.match(comment.strip()))


# ---------------------------------------------------------------- the detectors themselves


def test_the_detectors_tell_code_from_sentences():
    code = ["x = compute(y)", "import os", "return found", "rows.append(row)", "print('here', value)", "if not rows:", "for row in rows:",
            "def helper(a, b):", "total += 1", "log.debug('x')", "raise UserError('no')", "a = 1; b = 2", "del cache[key]"]  # fmt: skip
    prose = ["the rows of the table", "noqa: E731", "fmt: skip", "type: ignore[arg-type]", "name (required)", "a -> b", "one per sheet: index, name",
             "see SPEC 6", "blank", "FROM read_csv(...), FROM range(10): rows from a function", "e.g. sum(x) OVER ()", "label, value, basis",
             "noqa: BLE001 - the report must be given whatever breaks", "SHOW TABLES; DESCRIBE t reads only t", "x (the first), then y"]  # fmt: skip
    assert [text for text in code if not is_python_code(text)] == []
    assert [text for text in prose if is_python_code(text)] == []
    js_code = ["const x = compute(y);", "return found;", "console.log(x)", "if (!rows.length) {", "}", "} else {", "store.set({ open: true });",
               "import { html } from './lib.js';", "state.count = 0;", "debugger", "let i = 0"]  # fmt: skip
    js_prose = ["The strip lies over the top of the view, so nothing under it moves.", "<PinStrip ctx request onClose />  request = {source}",
                "a (top) and b (bottom)", "returns the rows", "if the table is empty, show the hint", "ctx      the view's context (index.js)",
                "---- size it ----", "e.g. 'vlook' -> ['vlook', 'join']"]  # fmt: skip
    assert [text for text in js_code if not is_js_code(text)] == []
    assert [text for text in js_prose if is_js_code(text)] == []
    assert is_python_code("found = rows.page(case, nid)", {"found", "rows", "case", "nid"})
    assert not is_python_code("g = r_seg - r_rest", {"found", "rows", "case", "nid"})  # a formula about names the code does not have
    assert [text for _, text in js_comments("// What this file is for.\n// const example = use();\nconst a = 1;\n// const b = 2;\n/* a note */\n")] == ["const b = 2;", "a note"]
    assert MARKS.search("# TODO: later") and MARKS.search("// fixme: this") and MARKS.search("XXX") and MARKS.search("/* todo: tidy */")
    assert not MARKS.search("what to do next; todo = [f for f in found]; entry['todo']; while todo: todo: list[int] = []")


# ---------------------------------------------------------------- app/


def test_no_marks_of_unfinished_work():
    found = []
    for path in ours(".py", ".js", ".css", ".html"):
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            if MARKS.search(line):
                found.append(f"{path.relative_to(REPO)}:{number} {line.strip()[:120]}")
    assert not found, "\n".join(found)


def test_no_debug_prints_in_python():
    found = []
    for path in ours(".py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and getattr(node.func, "id", "") in ("print", "breakpoint", "pprint"):
                found.append(f"{path.relative_to(REPO)}:{node.lineno} {node.func.id}()")
            if isinstance(node, (ast.Import, ast.ImportFrom)):
                names = [alias.name for alias in node.names] + ([node.module] if isinstance(node, ast.ImportFrom) and node.module else [])
                if {"pdb", "ipdb", "pprint", "traceback", "icecream"} & {name.split(".")[0] for name in names}:
                    found.append(f"{path.relative_to(REPO)}:{node.lineno} imports {names}")
    assert not found, "\n".join(found)


def test_no_debug_prints_in_javascript():
    found = []
    for path in ours(".js"):
        tokens = [(line, str(value)) for kind, line, value in texts.js_tokens(path.read_text(encoding="utf-8")) if kind == "code"]
        for at, (line, word) in enumerate(tokens):
            after = [value for _, value in tokens[at + 1 : at + 3]]
            if word == "debugger" or (word == "console" and after[:1] == ["."] and after[1:] not in (["warn"], ["error"])) or (word == "alert" and after[:1] == ["("]):
                found.append(f"{path.relative_to(REPO)}:{line} {word}{''.join(after)}")
    assert not found, "\n".join(found)
    for page in ours(".html"):
        assert not re.search(r"console\.(log|debug|info|trace)|\bdebugger\b|\balert\(", page.read_text(encoding="utf-8")), page.name


def test_no_code_left_in_comments():
    found = []
    for path in ours(".py"):
        source = path.read_text(encoding="utf-8")
        known = known_names(ast.parse(source))
        found += [f"{path.relative_to(REPO)}:{line} # {text[:110]}" for line, text in python_comments(source) if is_python_code(text, known)]
    for path in ours(".js"):
        found += [f"{path.relative_to(REPO)}:{line} // {text[:110]}" for line, text in js_comments(path.read_text(encoding="utf-8")) if is_js_code(text)]
    assert not found, "\n".join(found)


def test_every_javascript_file_parses():
    import playwright

    node = Path(playwright.__file__).parent / "driver" / "node"
    assert node.is_file(), "the node that comes with Playwright is the one this project checks JavaScript with"
    files = ours(".js")
    assert len(files) >= 55

    def check(path: Path) -> str | None:
        done = subprocess.run([str(node), "--check", str(path)], capture_output=True, text=True, timeout=60)
        return None if done.returncode == 0 else f"{path.relative_to(REPO)}: {done.stderr.strip().splitlines()[:4]}"

    with ThreadPoolExecutor(4) as pool:
        failed = [problem for problem in pool.map(check, files) if problem]
    assert not failed, "\n".join(failed)
    broken = REPO / "tests" / "qa" / "__broken_check__.js"  # the check must be able to fail
    assert not broken.exists()


def test_node_check_fails_on_a_broken_file(tmp_path):
    import playwright

    node = Path(playwright.__file__).parent / "driver" / "node"
    bad = tmp_path / "bad.js"
    bad.write_text("import { x } from './y.js';\nconst a = ;\n", encoding="utf-8")
    good = tmp_path / "good.js"
    good.write_text("import { x } from './y.js';\nexport const a = x ?? 1;\n", encoding="utf-8")
    assert subprocess.run([str(node), "--check", str(bad)], capture_output=True, timeout=60).returncode != 0
    assert subprocess.run([str(node), "--check", str(good)], capture_output=True, timeout=60).returncode == 0


def test_every_python_file_compiles_and_every_module_has_a_docstring():
    for path in ours(".py"):
        tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
        assert ast.get_docstring(tree), f"{path.relative_to(REPO)} does not say what it is for"


# ---------------------------------------------------------------- the ignore files


def _patterns(name: str) -> list[str]:
    lines = (REPO / name).read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.lstrip().startswith("#")]


def _git_ignores(patterns: list[str], path: str) -> bool:
    """Whether .gitignore patterns (the simple kinds this project uses) cover a path of the repo."""
    parts = path.split("/")
    for pattern in patterns:
        anchored, folder = pattern.startswith("/"), pattern.endswith("/")
        core = pattern.strip("/")
        if anchored:
            if parts[0] == core and (len(parts) > 1 or not folder):
                return True
        elif any(fnmatch(part, core) for part in (parts[:-1] if folder else parts)):
            return True
    return False


def test_gitignore_keeps_data_caches_and_notes_out():
    patterns = _patterns(".gitignore")
    must_ignore = [
        "data/cases/c_ab12cd34/case.duckdb", "data/cases/c_ab12cd34/files/f1_shipments.csv", ".build/progress-qa.md", ".venv/bin/python",
        "app/__pycache__/main.cpython-312.pyc", "tests/qa/__pycache__/x.pyc", ".pytest_cache/v/cache/lastfailed", ".DS_Store", "app/static/.DS_Store",
        "scratch.duckdb", "data/cases/c_ab12cd34/case.duckdb.wal", "exports/deck.pptx", "test-results/trace.zip",
    ]  # fmt: skip
    must_keep = [
        "app/main.py", "app/static/vendor/echarts.min.js", "tests/fixtures/late_deliveries/shipments.csv", "tests/fixtures/late_deliveries/truth.json",
        "docs/SPEC.md", "tests/qa/test_hygiene.py", "requirements.txt", "Dockerfile", "compose.yaml", "auger", ".gitignore", ".dockerignore",
        "app/static/js/views/data/index.js", "tools/shot.py",
    ]  # fmt: skip
    assert [path for path in must_ignore if not _git_ignores(patterns, path)] == []
    assert [path for path in must_keep if _git_ignores(patterns, path)] == []


def test_dockerignore_sends_only_what_the_image_needs():
    patterns = _patterns(".dockerignore")
    assert patterns[0] == "**", "everything is left out first; what the image needs is named after it"
    kept = [pattern[1:] for pattern in patterns if pattern.startswith("!")]
    assert kept == ["requirements.txt", "app/**"]  # the app ships no data of any kind
    after = patterns[1 + len(kept) :]
    assert all(not pattern.startswith("!") for pattern in after)
    assert {"**/__pycache__", "**/*.pyc", "**/.DS_Store", "**/.claude"} <= set(after)  # caches and tool folders under app/ stay out
    docker = (REPO / "Dockerfile").read_text(encoding="utf-8")
    copies = re.findall(r"^COPY\s+(\S+)\s", docker, re.M)
    assert copies == ["requirements.txt", "app"]  # the image is built from exactly what is sent
    for name in ("data", ".build", ".venv", "tests", "docs", ".git", ".pytest_cache", "tools", "HANDOFF.md", "sample_data"):
        assert not any(keep == name or keep.startswith(name + "/") for keep in kept), name


def test_nothing_that_should_not_ship_lies_under_app():
    shipped = [path for path in APP.rglob("*") if path.is_file()]
    odd = [
        str(path.relative_to(REPO)) for path in shipped
        if "__pycache__" not in path.parts and path.name != ".DS_Store"
        and (path.suffix in (".duckdb", ".wal", ".db", ".log", ".tmp", ".bak", ".orig", ".map", ".env", ".pem", ".key", ".zip", ".pptx") or path.name.startswith(".env"))
    ]  # fmt: skip
    assert odd == [], odd
    assert not (APP / "static" / "dev").exists()  # the demo pages were retired; the app ships no data or demo files
    fixture = sorted(path.name for path in (REPO / "tests" / "fixtures" / "late_deliveries").iterdir() if path.is_file())
    assert fixture == ["PROMPT.txt", "carriers.xlsx", "dc_daily.csv", "lanes.csv", "shipments.csv", "truth.json"]  # a test fixture only
    assert not (REPO / "data").exists() or _git_ignores(_patterns(".gitignore"), "data/x")
    monaco = STATIC / "vendor" / "monaco"
    shipped = [path for path in STATIC.rglob("*") if path.is_file()]
    assert sum(path.stat().st_size for path in shipped if monaco not in path.parents) < 8_000_000  # the frontend stays small enough to load at once
    # the code editor (Monaco: python, sql, json, plaintext; tools/vendor_monaco.py) loads when an editor is first made
    assert sum(path.stat().st_size for path in shipped if monaco in path.parents) < 7_000_000
