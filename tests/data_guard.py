"""The test suites never read or write the project's own data folder (agent settings, 2026-11-18).

tests/conftest.py calls `isolate()` before anything imports the app: AUGER_DATA (and CROSSDOCK_DATA, the old name,
when the caller set it) then point at a new temporary folder for the whole session, so a test or a server a test starts
without a data folder of its own lands there. `Guard` notes, at the start, every entry of the folders the app would
have used (./data, and the folder the caller's AUGER_DATA or CROSSDOCK_DATA named) with its size and modification time,
and at the end fails the run (exit status 1, one line per change) when any of that changed.

    protected(repo, environ) -> [Path]      the folders to keep as they are, before isolate() changes the environment
    isolate(environ) -> Path                the session's temporary data folder (already made)
    snapshot(folders) -> {str: tuple}       every entry under them: (kind, size, mtime in ns); a missing folder too
    changes(before, after) -> [str]         "added: ...", "removed: ...", "changed: ..." lines, sorted
    Guard(folders).finish(session)          compares and sets session.exitstatus; removes the temporary folder
"""

from __future__ import annotations

import os
import shutil
import tempfile
from collections.abc import Iterable, MutableMapping
from pathlib import Path

SHOWN = 20  # change lines printed; the rest are counted ("+N more")


def _named(value: str | None, repo: Path) -> Path | None:
    if not value or not value.strip():
        return None
    path = Path(value.strip()).expanduser()
    return (path if path.is_absolute() else repo / path).resolve()


def protected(repo: Path, environ: MutableMapping[str, str] | None = None) -> list[Path]:
    """./data of the project, and the folders the caller's AUGER_DATA / CROSSDOCK_DATA name, each once."""
    environ = os.environ if environ is None else environ
    found: list[Path] = []
    for path in (repo.resolve() / "data", _named(environ.get("AUGER_DATA"), repo), _named(environ.get("CROSSDOCK_DATA"), repo)):
        if path is not None and path not in found:
            found.append(path)
    return found


def isolate(environ: MutableMapping[str, str] | None = None) -> Path:
    environ = os.environ if environ is None else environ
    folder = Path(tempfile.mkdtemp(prefix="auger-tests-data-")).resolve()
    environ["AUGER_DATA"] = str(folder)
    if "CROSSDOCK_DATA" in environ:
        environ["CROSSDOCK_DATA"] = str(folder)
    return folder


def snapshot(folders: Iterable[Path]) -> dict[str, tuple]:
    seen: dict[str, tuple] = {}
    for folder in folders:
        try:
            top = folder.lstat()
        except FileNotFoundError:
            seen[str(folder)] = ("missing",)
            continue
        seen[str(folder)] = ("folder", 0, top.st_mtime_ns)
        for root, dirs, files in os.walk(folder):
            for name in dirs + files:
                path = os.path.join(root, name)
                try:
                    info = os.lstat(path)
                except FileNotFoundError:
                    continue
                kind = "folder" if name in dirs else "file"
                seen[path] = (kind, 0 if kind == "folder" else info.st_size, info.st_mtime_ns)
    return seen


def changes(before: dict[str, tuple], after: dict[str, tuple]) -> list[str]:
    lines = [f"added: {path}" for path in after.keys() - before.keys()]
    lines += [f"removed: {path}" for path in before.keys() - after.keys()]
    lines += [f"changed: {path}" for path in before.keys() & after.keys() if before[path] != after[path]]
    return sorted(lines, key=lambda line: line.split(": ", 1)[1])


class Guard:
    def __init__(self, folders: list[Path], temporary: Path | None = None) -> None:
        self.folders = folders
        self.temporary = temporary
        self.before = snapshot(folders)

    def finish(self, session) -> list[str]:
        found = changes(self.before, snapshot(self.folders))
        if self.temporary is not None:
            shutil.rmtree(self.temporary, ignore_errors=True)
        if not found:
            return found
        said = [f"The tests changed the data folder ({', '.join(str(folder) for folder in self.folders)}):"]
        said += [f"  {line}" for line in found[:SHOWN]]
        if len(found) > SHOWN:
            said.append(f"  +{len(found) - SHOWN} more")
        reporter = session.config.pluginmanager.get_plugin("terminalreporter")
        for line in said:
            if reporter is not None:
                reporter.write_line(line, red=True)
            else:
                print(line)
        session.exitstatus = 1
        return found
