"""QA: the app's name before the rename ("crossdock", in any case) is gone (SPEC 43, agent rename, 2026-11-18).

Read here: app/, the launchers, compose.yaml, Dockerfile, .dockerignore, docs/ (docs/design/ holds history and is left
out), tools/ and tests/, every text file and every file or folder name. A line may name the old word only where the
allow list below says so, each entry with its reason: the code that still reads an old name (settings, the request
header, browser keys, a saved table's mark, the container the launcher replaces), the tests of that code, and the notes
that tell a reader what the old names were. An entry that no line uses any more fails too, so the list stays exact.
"""

from __future__ import annotations

import re
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
OLD = re.compile("crossdock", re.IGNORECASE)
SCOPE = ["app", "auger", "crossdock", "compose.yaml", "Dockerfile", ".dockerignore", "docs", "tools", "tests"]
LEFT_OUT = ("docs/design/",)  # design reviews written before the rename: history
SKIPPED_DIRS = {"__pycache__", ".pytest_cache"}

# Whole files whose subject is the old names: the code that reads them and the tests of that code.
WHOLE_FILES = {
    "app/setting_names.py": "reads every setting as AUGER_<NAME>, then as CROSSDOCK_<NAME>; says the old names at start",
    "app/static/js/storage-names.js": "moves the browser's crossdock.* keys to auger.* on load",
    "tests/qa/test_no_old_name.py": "this test: it names the word it looks for",
    "tests/verification/core/test_rename.py": "tests of the old setting names, the old header and the old table mark",
    "tests/verification/launcher/test_launcher.py": "tests of the launcher with old setting names and the old container",
    "tests/verification/js/storage-names.test.mjs": "tests of the browser key move",
    "tests/verification/ui/test_rename_storage.py": "the browser key move in a real page",
    "tests/data_guard.py": "keeps the tests off the data folder, also the one the old setting name CROSSDOCK_DATA names (agent settings)",
    "tests/qa/test_data_guard.py": "tests of that guard, with the old setting name too (agent settings)",
}

# Single lines: (file, a piece of the line, reason). Every line of the file that holds the old word must hold one piece.
LINES = [
    ("crossdock", None, "the launcher under the old name: a shim that runs ./auger (its file name is the old word)"),
    ("auger", "Settings under their names from before the rename (CROSSDOCK_*)", "the launcher reads old setting names"),
    ("auger", 'case "${old}" in CROSSDOCK_*)', "the launcher reads old setting names"),
    ("auger", 'new="AUGER_${old#CROSSDOCK_}"', "the launcher reads old setting names"),
    ("auger", 'OLD_CONTAINER="crossdock"', "up and down remove the container of the old name, status names it"),
    ("compose.yaml", "${AUGER_DATA:-${CROSSDOCK_DATA:-./data}}:/data", "compose run by hand still finds the data folder named by the old setting"),
    ("compose.yaml", "# (CROSSDOCK_DATA: the setting's name before the rename)", "says why the old name is there"),
    ("app/config.py", "before the rename, CROSSDOCK_<NAME> (app/setting_names.py", "says which names are read"),
    ("app/config.py", "(or their old names, CROSSDOCK_*)", "says which names are read"),
    ("app/config.py", "(or CROSSDOCK_<NAME>, its name before the", "says which names are read"),
    ("app/main.py", 'PAGE_HEADERS = (b"x-auger", b"x-crossdock")', "the old request header is still accepted"),
    ("app/main.py", "the X-Auger header (or X-Crossdock, its name before the rename;", "says so"),
    ("app/readers.py", '_NOTE_MARKS = (_NOTE_MARK, "crossdock.readers")', "a saved EDA's raw table marked before the rename is still read"),
    ("app/static/index.html", "// crossdock.theme: the key before the rename", "says why the old theme key is read"),
    ("app/static/index.html", "|| localStorage.getItem('crossdock.theme')", "the theme is read before any module could move it"),
    ("app/static/js/main.js", "keys kept under the old name (crossdock.*) move to auger.*", "says why storage-names.js is imported first"),
    ("docs/SETTINGS.md", "the app was called Crossdock and every setting was `CROSSDOCK_<NAME>`", "tells the reader the old names"),
    ("docs/SETTINGS.md", "first, then `CROSSDOCK_<NAME>`, so the new name wins when both are set. When any `CROSSDOCK_*`", "tells the reader the old names"),
    ("docs/ARCHITECTURE.md", "Auger was called Crossdock until 2026-11-18 (SPEC 43", "history note"),
    ("docs/ARCHITECTURE.md", "read: `CROSSDOCK_*` settings, the `X-Crossdock` header, `crossdock.*` keys", "history note"),
    ("docs/ARCHITECTURE.md", "the container `crossdock`, which `./auger up` replaces)", "history note"),
    ("docs/ARCHITECTURE.md", "`crossdock` runs it, under the name before", "the shim launcher"),
    ("docs/SPEC.md", "Auger (called Crossdock until 2026-11-18; section 43", "history note"),
    ("docs/SPEC.md", "launcher `./auger`, which `./crossdock` runs", "the shim launcher"),
    ("README.md", "`./crossdock` runs `./auger` under the app's name before the rename (Crossdock)", "the shim launcher"),
    ("README.md", "named `CROSSDOCK_*` are still read", "the old setting names"),
    ("tests/qa/test_identity.py", 'OLD_NAME = re.compile(r"\\bCrossdock\\b")', "checks that the launchers never say the old name"),
    ("tests/qa/test_identity.py", '@pytest.mark.parametrize("name", ["auger", "crossdock"])', "both launcher files are read"),
    ("tests/qa/test_no_practice.py", '"compose.yaml", "crossdock", "auger")', "both launcher files are read"),
    ("tests/qa/test_offline.py", '"${AUGER_DATA:-${CROSSDOCK_DATA:-./data}}:/data"', "the one mount of compose.yaml, as written"),
    ("tests/verification/js/data-venn.test.mjs", "assert.ok(!/crossdock/i.test(index.replace(", "checks the page holds no old name but the old theme key"),
    ("tests/verification/js/data-venn.test.mjs", "(cases?|crossdock|boards?|paths?)", "checks the shell shows no old name"),
    ("tests/verification/container/test_container.py", 'OLD_CONTAINER = "crossdock"', "never run `./auger up` while a container of the old name exists"),
]
SECTIONS = {"docs/SPEC.md": "## 43. The rename to Auger"}  # a section about the rename, whole


def _files(root: Path = REPO) -> list[Path]:
    found = []
    for name in [*SCOPE, "README.md"]:
        path = root / name
        if path.is_file():
            found.append(path)
        elif path.is_dir():
            found += [item for item in sorted(path.rglob("*")) if item.is_file() and not SKIPPED_DIRS.intersection(item.relative_to(root).parts)]
    return [path for path in found if not str(path.relative_to(root)).startswith(LEFT_OUT)]


def _section_lines(text: str, heading: str) -> set[int]:
    lines = text.splitlines()
    starts = [number for number, line in enumerate(lines) if line.startswith(heading)]
    assert len(starts) == 1, heading
    end = next((number for number in range(starts[0] + 1, len(lines)) if lines[number].startswith("## ")), len(lines))
    return set(range(starts[0], end))


def _scan(root: Path = REPO) -> tuple[list[str], set]:
    """(the lines and names that hold the old word outside the allow list, the allow-list entries used)."""
    offences, used = [], set()
    for path in _files(root):
        rel = str(path.relative_to(root))
        if OLD.search(rel) and not any(entry[0] == rel and entry[1] is None for entry in LINES):
            offences.append(f"{rel}: the old name in a file name")
        elif OLD.search(rel):
            used.add((rel, None))
        if rel in WHOLE_FILES:
            used.add((rel, "whole"))
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue  # pictures, parquet, zip fixtures
        if not OLD.search(text):
            continue
        section = _section_lines(text, SECTIONS[rel]) if rel in SECTIONS else set()
        if section:
            used.add((rel, "section"))
        pieces = [piece for name, piece, _ in LINES if name == rel and piece is not None]
        for number, line in enumerate(text.splitlines()):
            if not OLD.search(line) or number in section:
                continue
            hit = next((piece for piece in pieces if piece in line), None)
            if hit is None:
                offences.append(f"{rel}:{number + 1}: {line.strip()[:160]}")
            else:
                used.add((rel, hit))
    return offences, used


def test_no_old_name_outside_the_allow_list():
    files = {str(path.relative_to(REPO)) for path in _files()}
    assert {"app/main.py", "auger", "crossdock", "compose.yaml", "Dockerfile", ".dockerignore", "docs/SPEC.md", "README.md",
            "tools/shot.py", "tests/conftest.py", "app/static/index.html"} <= files  # fmt: skip
    assert not [name for name in files if name.startswith("docs/design/")] and len(files) > 500
    offences, used = _scan()
    assert not offences, "the old name is left in:\n  " + "\n  ".join(offences)
    stale = [f"{name}: {piece!r}" for name, piece, _ in LINES if (name, piece) not in used]
    stale += [name for name in WHOLE_FILES if (name, "whole") not in used]
    stale += [name for name in SECTIONS if (name, "section") not in used]
    assert not stale, "allow-list entries no line uses any more (remove them):\n  " + "\n  ".join(stale)


def test_every_entry_has_a_reason():
    assert all(len(reason) > 10 for reason in WHOLE_FILES.values())
    assert all(len(reason) > 5 for _, _, reason in LINES)


def test_the_guard_finds_the_old_word_in_any_case_in_lines_and_names_but_not_in_history(tmp_path):
    for text in ("crossdock", "Crossdock", "CROSSDOCK_X", "x-CrossDock"):
        assert OLD.search(text)
    assert not OLD.search("cross dock") and not OLD.search("auger")
    (tmp_path / "app" / "static").mkdir(parents=True)
    (tmp_path / "app" / "kept.py").write_text('log = logging.getLogger("auger")\nTMP = "CrossDock-"\n', encoding="utf-8")
    (tmp_path / "app" / "static" / "crossdock-old.css").write_text("/* fine */\n", encoding="utf-8")
    (tmp_path / "docs" / "design").mkdir(parents=True)
    (tmp_path / "docs" / "design" / "review.md").write_text("Crossdock, as it was then.\n", encoding="utf-8")
    (tmp_path / "tools").mkdir()
    (tmp_path / "tools" / "picture.png").write_bytes(b"\x89PNG\r\n\x1a\n\xff\xfe crossdock")
    offences, _ = _scan(tmp_path)
    assert offences == ['app/kept.py:2: TMP = "CrossDock-"', "app/static/crossdock-old.css: the old name in a file name"]
