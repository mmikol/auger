"""The registry of cases under DATA_DIR/cases: list, create, open, rename, delete, duplicate,
export to a zip and import from one; `rev_of` tells a case's revision without opening it.

Lock order: the registry lock may be held while taking a case lock, never the other way round.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
import string
import threading
import time
import zipfile
from pathlib import Path, PurePosixPath
from typing import BinaryIO

from app.case import CASE_NAME_MAX, RECIPE_SCHEMA, Case, check_case_name, now, read_json, validate_graph, write_json
from app.config import limit_said, limits, settings
from app.errors import NotFound, UserError
from app.sqlutil import norm

MAX_OPEN = limits.OPEN_EDAS  # databases kept open at once; older ones close and reopen on demand (AUGER_OPEN_EDAS)
IMPORT_MAX_ENTRIES = limits.ZIP_ENTRIES  # AUGER_ZIP_ENTRIES
IMPORT_SIZE_FACTOR = limits.ZIP_FACTOR  # an imported case may unpack to this many times MAX_UPLOAD_MB (AUGER_ZIP_FACTOR)
_TOP_FILES = ("case.json", "recipe.json", "history.json", "files.json")
_ID = re.compile(r"c_[a-z0-9]{8}")
_ALPHABET = string.ascii_lowercase + string.digits

_lock = threading.RLock()
_cases: dict[str, Case] = {}  # opened cases, least recently used first


def root() -> Path:
    return settings.DATA_DIR / "cases"


TRASH_MARK = ".trash.json"  # agent crud: in a deleted case's folder, {"deleted", "name"} (app/trash.py)


def trash_root() -> Path:
    """Where deleted cases wait (app/trash.py): DATA_DIR/trash/<case id>, the whole folder."""
    return settings.DATA_DIR / "trash"


def _new_id() -> str:
    while True:
        case_id = "c_" + "".join(secrets.choice(_ALPHABET) for _ in range(8))
        if not (root() / case_id).exists() and not (trash_root() / case_id).exists():  # a restored case keeps its id
            return case_id


def list_cases() -> list[dict]:
    """Every case as {"id", "name", "updated", "tables", "rows"}, newest first.

    Reads only case.json, so listing never opens a database.
    """
    found = []
    for folder in root().iterdir() if root().is_dir() else []:
        meta = read_json(folder / "case.json") if _ID.fullmatch(folder.name) else None
        if isinstance(meta, dict) and "name" in meta:
            entry = {key: meta.get(key, 0) for key in ("name", "updated", "tables", "rows")}
            found.append(({"id": folder.name, **entry}, (folder / "case.json").stat().st_mtime_ns))
    found.sort(key=lambda item: (str(item[0]["updated"]), item[1]), reverse=True)
    return [entry for entry, _ in found]


def create(name: str) -> Case:
    with _lock:
        root().mkdir(parents=True, exist_ok=True)
        case = Case.create(root() / _new_id(), name)
        _cases[case.id] = case
        return case


def get(case_id: str) -> Case:
    """The case with this id, opened on first use and kept; NotFound when there is none."""
    with _lock:
        case = _cases.pop(case_id, None)
        if case is None or case.dir.parent != root() or not case.dir.is_dir():
            folder = root() / case_id if isinstance(case_id, str) and _ID.fullmatch(case_id) else None
            if folder is None or not (folder / "case.json").is_file():
                raise NotFound("That EDA no longer exists.", "Go back to the list of EDAs.")
            case = Case(folder)
        _cases[case_id] = case  # most recently used last
        idle = list(_cases.values())[:-MAX_OPEN]
    for other in idle:  # keep memory bounded: an idle case gives up its database until it is used again
        if other.lock.acquire(blocking=False):
            try:
                other.close()
            finally:
                other.lock.release()
    return case


def rev_of(case_id: str) -> int | None:
    """The current revision of a case, or None when there is no such case. Cheap: an open case
    answers from memory and a closed one from its case.json; nothing is opened or closed."""
    case = _cases.get(case_id)  # no registry lock: this runs before every changing request and must never wait
    if case is not None and case.dir.parent == root() and case.dir.is_dir():
        return case.rev
    if not (isinstance(case_id, str) and _ID.fullmatch(case_id)):
        return None
    meta = read_json(root() / case_id / "case.json")
    return int(meta.get("rev", 0)) if isinstance(meta, dict) else None


def rename(case_id: str, name: str) -> Case:
    case = get(case_id)
    case.rename(name)
    return case


def delete(case_id: str) -> dict:
    """Move a case, whole, to the trash (app/trash.py restores it, or removes it for good after
    AUGER_TRASH_DAYS); returns {"id", "name", "deleted"}."""
    with _lock:
        case = get(case_id)
        with case.lock:
            case.close()
            _cases.pop(case_id, None)
            trash_root().mkdir(parents=True, exist_ok=True)
            mark = {"id": case_id, "name": case.name, "deleted": now()}
            write_json(case.dir / TRASH_MARK, mark)
            os.replace(case.dir, trash_root() / case_id)  # from here on the case is gone for every other request
    return mark


def _copy_name(name: str) -> str:
    taken = {norm(case["name"]) for case in list_cases()}
    candidate, number = f"{name} copy", 1
    while norm(candidate) in taken:
        number += 1
        candidate = f"{name} copy {number}"
    return candidate[-CASE_NAME_MAX:]


def duplicate(case_id: str) -> Case:
    """A full copy under a new id, named "<name> copy". The cache database is copied too, so the
    copy opens without rebuilding anything."""
    source = get(case_id)
    staging = root() / f".copy-{secrets.token_hex(6)}"
    try:
        with source.lock:
            source.close()  # everything is flushed to db.duckdb before it is copied
            shutil.copytree(source.dir, staging, ignore=shutil.ignore_patterns("tmp", "*.wal", "*.tmp"))
        with _lock:
            new_id, stamp = _new_id(), now()
            meta = {**source.meta, "id": new_id, "name": _copy_name(source.name), "created": stamp, "updated": stamp}
            write_json(staging / "case.json", {**meta, "rev": 0})
            os.replace(staging, root() / new_id)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return get(new_id)


def _exportable(relative: PurePosixPath) -> bool:
    """True for the files that make up a case: the four JSON files, uploads and documents.
    The cache database and temporary files are left out (they are rebuilt)."""
    if relative.as_posix() in _TOP_FILES:
        return True
    return len(relative.parts) > 1 and relative.parts[0] in ("files", "docs") and relative.suffix != ".tmp"


def export_zip(case_id: str) -> Path:
    """Write the case folder, minus the cache database, to a zip file and return its path.
    The caller deletes the file once it is sent."""
    case = get(case_id)
    out_dir = settings.DATA_DIR / "tmp"
    out_dir.mkdir(parents=True, exist_ok=True)
    for stale in out_dir.glob("*.zip"):  # left behind if a download was interrupted
        if time.time() - stale.stat().st_mtime > 3600:
            stale.unlink(missing_ok=True)
    path = out_dir / f"{case_id}-{secrets.token_hex(4)}.zip"
    with case.lock, zipfile.ZipFile(path, "w", zipfile.ZIP_DEFLATED) as archive:
        for item in sorted(case.dir.rglob("*")):
            relative = PurePosixPath(item.relative_to(case.dir).as_posix())
            if item.is_file() and _exportable(relative):
                archive.write(item, relative.as_posix())
    return path


def _zip_root(names: set[str]) -> str:
    """"" when case.json sits at the top of the zip, "folder/" when the zip wraps a single folder."""
    if "case.json" in names:
        return ""
    wrapped = {name.split("/", 1)[0] + "/" for name in names if name.count("/") == 1 and name.endswith("/case.json")}
    return wrapped.pop() if len(wrapped) == 1 else ""


def _unpack(archive: zipfile.ZipFile, staging: Path) -> None:
    """Write the case files found in the zip into the staging folder."""
    entries: dict[str, zipfile.ZipInfo] = {}
    for info in archive.infolist():
        name = info.filename.replace("\\", "/")
        parts = PurePosixPath(name).parts
        if name.startswith("/") or ".." in parts or (parts and ":" in parts[0]):
            raise UserError("That zip holds files that point outside the EDA folder, so it was not imported.")
        if not info.is_dir():
            entries[name] = info
    prefix = _zip_root(set(entries))
    members = {
        name[len(prefix) :]: info
        for name, info in entries.items()
        if name.startswith(prefix) and _exportable(PurePosixPath(name[len(prefix) :]))
    }
    if "case.json" not in members or "recipe.json" not in members:
        raise UserError("That file is not an Auger EDA.", "Pick a zip made with Export in Auger.")
    size = sum(info.file_size for info in members.values())
    if len(members) > IMPORT_MAX_ENTRIES:
        raise UserError(f"That EDA is too large to import: it holds {len(members):,} files, more than {limit_said('ZIP_ENTRIES', IMPORT_MAX_ENTRIES, 'files')}.")
    if size > settings.MAX_UPLOAD_MB * IMPORT_SIZE_FACTOR * 1024 * 1024:
        raise UserError(
            f"Too large: unpacks to {size / 1024 / 1024:,.1f} MB, over "
            f"{settings.MAX_UPLOAD_MB * IMPORT_SIZE_FACTOR:,} MB (AUGER_MAX_UPLOAD_MB x AUGER_ZIP_FACTOR)."
        )
    for name, info in members.items():
        target = staging / name
        target.parent.mkdir(parents=True, exist_ok=True)
        with archive.open(info) as packed, open(target, "wb") as out:
            shutil.copyfileobj(packed, out)


def import_zip(source: BinaryIO | Path) -> Case:
    """A new case from an exported zip.

    An entry that would land outside the case folder refuses the whole file; entries that are not
    part of a case (a stray database, system files) are skipped.
    """
    not_a_case = UserError("That file is not an Auger EDA.", "Pick a zip made with Export in Auger.")
    staging = root() / f".import-{secrets.token_hex(6)}"
    try:
        try:
            with zipfile.ZipFile(source) as archive:
                _unpack(archive, staging)
        except (zipfile.BadZipFile, RuntimeError, ValueError, OSError):
            raise not_a_case from None
        meta, recipe = read_json(staging / "case.json"), read_json(staging / "recipe.json")
        if not isinstance(meta, dict) or not isinstance(recipe, dict):
            raise not_a_case
        if recipe.get("schema", RECIPE_SCHEMA) > RECIPE_SCHEMA:
            raise UserError("That EDA was made with a newer version of Auger.", "Update Auger, then import it.")
        validate_graph(recipe)
        with _lock:
            new_id, stamp = _new_id(), now()
            name = check_case_name(meta.get("name") or "Imported EDA")
            write_json(staging / "case.json", {**meta, "id": new_id, "name": name, "updated": stamp, "rev": 0})
            os.replace(staging, root() / new_id)
    except BaseException:
        shutil.rmtree(staging, ignore_errors=True)
        raise
    return get(new_id)


def close_all() -> None:
    """Close every open database and forget the open cases (shutdown and tests)."""
    with _lock:
        opened = list(_cases.values())
        _cases.clear()
    for case in opened:
        case.close()
