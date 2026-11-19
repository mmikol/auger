"""QA: the settings file (agent settings, 2026-11-18; docs/SETTINGS.md "The settings file", SPEC 44).

auger.env.example lists every setting of docs/SETTINGS.md, commented out, with the default app/config.py has; auger.env
stays out of git and of the image; compose.yaml reads the file through env_file (optional), takes the container's
memory and CPUs from AUGER_CONTAINER_*, and pins only the container's own folder and port, so nothing in compose
outranks the file.
"""

from __future__ import annotations

import re
from fnmatch import fnmatch
from pathlib import Path

from app import config, settings_table
from app.config import LIMITS

REPO = Path(__file__).resolve().parents[2]
EXAMPLE = REPO / "auger.env.example"


def example_lines() -> dict[str, tuple[str, str]]:
    """{setting: (default, label)} of auger.env.example."""
    found = {}
    for line in EXAMPLE.read_text(encoding="utf-8").splitlines():
        match = re.fullmatch(r"# (AUGER_[A-Z0-9_]+)=(\S*)\s+# (.+)", line)
        if match:
            found[match.group(1)] = (match.group(2), match.group(3))
    return found


def documented() -> set[str]:
    """Every setting named in the first column of a table of docs/SETTINGS.md."""
    text = (REPO / "docs" / "SETTINGS.md").read_text(encoding="utf-8")
    return set(re.findall(r"^\| `(AUGER_[A-Z0-9_]+)` \|", text, re.M))


def test_the_example_lists_every_documented_setting_and_nothing_else():
    listed = example_lines()
    assert set(listed) == documented()
    assert list(listed)[: len(settings_table.PLAIN)] == [f"AUGER_{plain.key}" for plain in settings_table.PLAIN]
    for plain in settings_table.PLAIN:  # one short label (a limit's comes from what app/config.py says it bounds)
        assert 3 <= len(listed[f"AUGER_{plain.key}"][1].split()) <= 16, plain.key
    assert all(label.strip() for _, label in listed.values())
    every_line = [line for line in EXAMPLE.read_text(encoding="utf-8").splitlines() if line.strip()]
    assert all(line.startswith("#") for line in every_line)  # all commented out: the example changes nothing


def test_the_example_defaults_are_the_app_defaults():
    listed = example_lines()
    for limit in LIMITS:
        default = listed[limit.setting][0]
        assert (float(default) if isinstance(limit.default, float) else int(default)) == limit.default, limit.setting
    for key, value in config.DEFAULTS.items():
        written = listed[f"AUGER_{key}"][0]
        if written:  # THREADS depends on the computer: the label says how
            assert written == str(value), key
        else:
            assert "default " in listed[f"AUGER_{key}"][1], key
    assert listed["AUGER_DATA"][0] == "./data" and (config.REPO_ROOT / "data") == REPO / "data"


def _ignores(patterns: list[str], path: str) -> bool:
    ignored = False
    for pattern in patterns:
        keep = pattern.startswith("!")
        core = pattern.lstrip("!")
        anchored = core.startswith("/")
        core = core.strip("/")
        parts = path.split("/")
        hit = fnmatch(path, core) or (parts[0] == core if anchored else any(fnmatch(part, core) for part in parts))
        if core == "**":
            hit = True
        if hit:
            ignored = not keep
    return ignored


def _patterns(name: str) -> list[str]:
    lines = (REPO / name).read_text(encoding="utf-8").splitlines()
    return [line.strip() for line in lines if line.strip() and not line.startswith("#")]


def test_the_settings_file_stays_out_of_git_and_of_the_image_and_the_example_is_kept():
    git = _patterns(".gitignore")
    assert _ignores(git, "auger.env") and not _ignores(git, "auger.env.example")
    docker = _patterns(".dockerignore")
    assert _ignores(docker, "auger.env") and _ignores(docker, "auger.env.example")  # the image is built without either


def test_compose_reads_the_file_and_nothing_in_it_outranks_the_file():
    compose = (REPO / "compose.yaml").read_text(encoding="utf-8")
    code = "\n".join(line.split(" #")[0].rstrip() for line in compose.splitlines() if not line.lstrip().startswith("#"))
    assert "    mem_limit: ${AUGER_CONTAINER_MEMORY:-0}\n" in code + "\n"
    assert "    cpus: ${AUGER_CONTAINER_CPUS:-0}\n" in code + "\n"
    assert re.search(r"env_file:\n\s+- path: \$\{AUGER_ENV_FILE:-auger\.env\}\n\s+required: false\n", code)
    environment = code[code.index("    environment:") :].split("\n    restart:")[0]
    assert re.findall(r"^\s+(AUGER_\w+):\s*(.+)$", environment, re.M) == [("AUGER_DATA", "/data"), ("AUGER_PORT", '"8321"')]
    assert "127.0.0.1:${AUGER_PORT:-8321}:8321" in code


def test_the_launcher_keeps_its_own_settings_out_of_the_container():
    launcher = (REPO / "auger").read_text(encoding="utf-8")
    kept_out = re.search(r"\n\s+(AUGER_DATA \| [^)]+)\) continue ;;", launcher).group(1).split(" | ")
    own = {f"AUGER_{plain.key}" for plain in settings_table.PLAIN if plain.reader in ("launcher", "script", "shell")}
    own -= {f"AUGER_{key}" for key in settings_table.CONTAINER_KEYS}  # the app shows the container's size
    assert own <= set(kept_out)
    assert {"AUGER_DATA", "AUGER_PORT", "AUGER_SOURCES"} <= set(kept_out)  # compose.yaml and the launcher write these
