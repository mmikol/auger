"""The trash of EDAs (agent crud, SPEC 38). `cases.delete` moves a case's folder, whole, to
DATA_DIR/trash/<case id> with a mark file {"id", "name", "deleted"}; from there it is restored under
the same id, or removed for good: by the user, or by `purge` once it has been there longer than
AUGER_TRASH_DAYS.

    listing() -> [{"id", "name", "updated", "tables", "rows", "deleted", "until"}]   newest deletion first
    restore(case_ids) -> [Case]          back in the list as they were, ids and all
    delete_forever(case_ids) -> int      how many were removed
    purge(now=None) -> [case ids]        removes what is older than AUGER_TRASH_DAYS; run by every listing

Every call takes the registry lock of `cases` while it moves a folder, so a case is never in both places.
"""

from __future__ import annotations

import os
import re
import secrets
import shutil
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from app import cases
from app.case import Case, read_json, write_json
from app.config import limits
from app.errors import NotFound, UserError

_ID = re.compile(r"c_[a-z0-9]{8}")
_STAMP = "%Y-%m-%dT%H:%M:%SZ"


def _when(text: Any, fallback: datetime) -> datetime:
    try:
        return datetime.strptime(str(text), _STAMP).replace(tzinfo=timezone.utc)
    except ValueError:
        return fallback


def _entries() -> list[tuple[Path, dict, datetime]]:
    """(folder, case.json, when it was deleted) of every case in the trash. A folder without a mark
    (a stop between writing it and moving the folder cannot leave one, but a hand can) counts from
    the time the folder last changed."""
    found = []
    trash = cases.trash_root()
    for folder in trash.iterdir() if trash.is_dir() else []:
        if not (_ID.fullmatch(folder.name) and folder.is_dir()):
            continue
        meta = read_json(folder / "case.json")
        if not isinstance(meta, dict):
            continue
        mark = read_json(folder / cases.TRASH_MARK)
        changed = datetime.fromtimestamp(folder.stat().st_mtime, timezone.utc)
        deleted = _when(mark.get("deleted"), changed) if isinstance(mark, dict) else changed
        found.append((folder, meta, deleted))
    return found


def _stamp(moment: datetime) -> str:
    return moment.strftime(_STAMP)


def purge(now: datetime | None = None) -> list[str]:
    """Remove for good every case deleted more than AUGER_TRASH_DAYS days ago; returns their ids."""
    moment = now or datetime.now(timezone.utc)
    keep = timedelta(days=limits.TRASH_DAYS)
    gone = []
    with cases._lock:
        for folder, _meta, deleted in _entries():
            if moment - deleted > keep:
                _remove(folder)
                gone.append(folder.name)
    return gone


def listing() -> list[dict]:
    """The cases in the trash, the most recently deleted first, each with the moment it goes for good ("until")."""
    purge()
    keep = timedelta(days=limits.TRASH_DAYS)
    rows = []
    for folder, meta, deleted in _entries():
        entry = {key: meta.get(key, 0) for key in ("name", "updated", "tables", "rows")}
        rows.append({"id": folder.name, **entry, "deleted": _stamp(deleted), "until": _stamp(deleted + keep)})
    rows.sort(key=lambda row: (row["deleted"], row["id"]), reverse=True)
    return rows


def _ids(case_ids: Any) -> list[str]:
    if not isinstance(case_ids, list) or not case_ids or not all(isinstance(item, str) for item in case_ids):
        raise UserError("Pick the EDAs.")
    return list(dict.fromkeys(case_ids))


def _in_trash(case_ids: list[str]) -> list[Path]:
    folders = [cases.trash_root() / case_id for case_id in case_ids]
    missing = [case_id for case_id, folder in zip(case_ids, folders) if not (_ID.fullmatch(case_id) and (folder / "case.json").is_file())]
    if missing:
        count = len(missing)
        raise NotFound(f"{count} of these EDAs {'is' if count == 1 else 'are'} no longer in Deleted.", "Look at the list again.")
    return folders


def restore(case_ids: Any) -> list[Case]:
    """Put cases back in the list, under their own ids. All or none: an id that is not in the trash
    refuses the whole call."""
    picked = _ids(case_ids)
    with cases._lock:
        folders = _in_trash(picked)
        taken = [case_id for case_id in picked if (cases.root() / case_id).exists()]
        if taken:
            raise UserError("An EDA with that id is already in the list.", "Delete it permanently first.")
        cases.root().mkdir(parents=True, exist_ok=True)
        for case_id, folder in zip(picked, folders):
            (folder / cases.TRASH_MARK).unlink(missing_ok=True)
            meta = read_json(folder / "case.json")
            if isinstance(meta, dict):  # the open page of this case has an older revision: it reloads
                write_json(folder / "case.json", {**meta, "rev": int(meta.get("rev", 0)) + 1})
            os.replace(folder, cases.root() / case_id)
    return [cases.get(case_id) for case_id in picked]


def _remove(folder: Path) -> None:
    """Take a folder out of the trash at once (renamed first, so a half-removed case is never listed), then delete it."""
    doomed = folder.parent / f".removing-{folder.name}-{secrets.token_hex(4)}"
    os.replace(folder, doomed)
    shutil.rmtree(doomed, ignore_errors=True)


def delete_forever(case_ids: Any) -> int:
    """Remove cases from the trash for good. All or none, like `restore`."""
    picked = _ids(case_ids)
    with cases._lock:
        for folder in _in_trash(picked):
            _remove(folder)
    return len(picked)


def delete(case_ids: Any) -> list[dict]:
    """Move several cases to the trash; returns their marks ({"id", "name", "deleted"}). Every id is
    checked first, so a missing one moves nothing."""
    picked = _ids(case_ids)
    with cases._lock:
        for case_id in picked:
            cases.get(case_id)  # NotFound for one that is not in the list
        return [cases.delete(case_id) for case_id in picked]


def duplicate(case_ids: Any) -> list[Case]:
    """A full copy of each case, named "<name> copy" (cases.duplicate), in the order given."""
    picked = _ids(case_ids)
    for case_id in picked:
        cases.get(case_id)
    return [cases.duplicate(case_id) for case_id in picked]
