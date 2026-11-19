"""One case: its folder, lock and DuckDB connection, the recipe with undo/redo, the files registry
and the autosaved documents.

The recipe is what matters: db.duckdb is only a cache that can be rebuilt from it at any time.
`recipe`, `files` and `meta` are replaced, never changed in place, so a reference taken under the
lock stays a consistent snapshot.

A change with an undo step lives in two files, history.json and recipe.json. The history is saved
first and names the change it belongs to ("saving": the recipe it starts from and the one it leads
to), so an app that is stopped between the two files finishes the change when the case is next
opened: the recipe and its undo and redo steps never disagree, and no step is lost.

Lanes (SPEC 13). `case.query(sql, params, lane=...)` and `with case.db(lane) as cur:` run on one of
LANES. A new call on a lane first stops the older call still running on it - before waiting for
the lock - and that older call ends with `errors.Cancelled`. Without a lane nothing is cancelled.
"Newer" is decided when the request arrives, not when it reaches the database: `Lane.stamp(name)`
(what `app.api.request_lane` returns) carries the order of arrival, so a request that was held up
on its way can never stop one that came after it. A plain name is stamped when the call is made.

Revisions (SPEC 13). `case.rev` grows with every saved change to the recipe, the files or the
name. A request that says which revision it has seen (the X-Rev header, kept in `seen_rev` by
app.main) is refused with `stale_error` when the case has moved on, and nothing changes. Saving
a document (notes, charts, deck, ui) is exempt both ways: it never moves the revision, so typing
notes cannot make any window stale, and it is never refused for an old one.
"""

from __future__ import annotations

import hashlib
import itertools
import logging
import os
import tempfile
import threading
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Iterator

import duckdb
import orjson

from app.config import limit_said, limits, memory_problem, settings
from app.errors import Cancelled, NotFound, UserError
from app.measures import NAMING
from app.naming import pin_old_names
from app.sqlutil import DATABASE_FILE, connect, damaged, norm

log = logging.getLogger("auger")

RECIPE_SCHEMA = 1
NAME_MAX = limits.NAME_TABLE_CHARS  # longest table name (AUGER_NAME_TABLE_CHARS)
CASE_NAME_MAX = limits.NAME_EDA_CHARS  # AUGER_NAME_EDA_CHARS
HISTORY_MAX = limits.UNDO_STEPS  # undo snapshots kept (AUGER_UNDO_STEPS)
HISTORY_MAX_BYTES = limits.UNDO_MB * 1_000_000  # AUGER_UNDO_MB
LOG_MAX = 2000  # entries kept in the change history
DOC_NAMES = ("notes", "charts", "deck", "ui")
ID_PREFIX = {"node": "n", "step": "s", "file": "f", "chart": "ch", "slide": "sl"}
LANES = ("grid", "profile", "preview", "join", "explore")  # kinds of read where only the newest call matters
LANE_POLL_S = 0.05  # how often a call waiting for the lock stops the older call of its lane again


@dataclass
class Seen:
    """The revision of a case that the request in progress says it has seen (its X-Rev header)."""

    case_id: str
    rev: int


seen_rev: ContextVar[Seen | None] = ContextVar("auger_seen_rev", default=None)


def stale_error(rev: int) -> UserError:
    """The refusal of a change made against an older revision of the case; `rev` is the current one."""
    return UserError(
        "Changed in another window; nothing done.",
        "Do it again on the newest version.",
        code="stale",
        status=409,
        rev=rev,
    )


def damaged_error() -> UserError:
    """What a request is told when the cache of its case had to be thrown away under it."""
    return UserError(
        "The working copy was damaged and discarded; nothing is lost.",
        "Do it again: the tables rebuild from the files.",
        code="damaged",
        status=503,
    )


_arrivals = itertools.count(1)  # one counter for the process: the order in which lane calls and requests arrived


class Lane(str):
    """The name of a lane together with a place in the order of arrival. Works wherever the plain
    name does; `Case.db` / `Case.query` read the place to tell the newer of two calls."""

    seq: int

    @classmethod
    def stamp(cls, name: str) -> "Lane":
        """`name` (one of LANES) marked as arriving now."""
        if name not in LANES:
            raise ValueError(f"{name!r} is not a lane; use one of {LANES}")
        lane = cls(name)
        lane.seq = next(_arrivals)
        return lane


@dataclass
class _Call:
    """One call on a lane: when it arrived, the cursors it runs on now, and whether a newer call
    has taken its place."""

    seq: int
    cursors: list = field(default_factory=list)
    cancelled: bool = False


def now() -> str:
    """The current time as stored in case files (UTC, to the second)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _staged(path: Path, data: Any) -> Path:
    """The JSON written in full under a temporary name next to `path`; `os.replace` puts it in place."""
    payload = data if isinstance(data, bytes) else orjson.dumps(data)
    path.parent.mkdir(exist_ok=True)  # only the last folder (docs/ of an imported case): a case that was deleted stays gone
    handle, temp = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.", suffix=".tmp")
    try:
        with os.fdopen(handle, "wb") as out:
            out.write(payload)
            out.flush()
            os.fsync(out.fileno())
    except BaseException:
        Path(temp).unlink(missing_ok=True)
        raise
    return Path(temp)


def write_json(path: Path, data: Any) -> None:
    """Write a JSON file so that a crash leaves the old file or the new one, never half of either."""
    temp = _staged(path, data)
    try:
        os.replace(temp, path)
    except BaseException:
        temp.unlink(missing_ok=True)
        raise


def _fingerprint(blob: bytes) -> str:
    return hashlib.sha1(blob).hexdigest()


def read_json(path: Path, default: Any = None) -> Any:
    """The parsed file, or `default` when it is missing or cannot be read."""
    try:
        return orjson.loads(path.read_bytes())
    except (OSError, orjson.JSONDecodeError):
        return default


def new_recipe() -> dict:
    return {"schema": RECIPE_SCHEMA, "seq": {"node": 0, "step": 0}, "nodes": {}, "naming": NAMING}  # naming: app/naming.py


def check_case_name(name: Any) -> str:
    text = " ".join(name.split()) if isinstance(name, str) else ""
    if not text:
        raise UserError("Give the EDA a name.")
    if len(text) > CASE_NAME_MAX:
        raise UserError(f"That name is too long. Keep it under {limit_said('NAME_EDA_CHARS', CASE_NAME_MAX)}.")
    return text


def check_table_name(name: Any) -> str:
    """A table name as stored: white space tidied, 1-60 characters, not starting with "__"."""
    text = " ".join(name.split()) if isinstance(name, str) else ""
    if not text:
        raise UserError("Give the table a name.")
    if len(text) > NAME_MAX:
        raise UserError(f"That table name is too long. Keep it under {limit_said('NAME_TABLE_CHARS', NAME_MAX)}.")
    if text.startswith("__"):
        raise UserError('A table name cannot start with "__".', "Auger keeps those names for itself.")
    return text


def validate_graph(recipe: dict) -> None:
    """Every table has a usable, unique name, every input exists and nothing is built from itself."""
    nodes = recipe.get("nodes")
    if not isinstance(nodes, dict):
        raise UserError("That recipe cannot be read.")
    names: set[str] = set()
    for node in nodes.values():
        name = node.get("name")
        if check_table_name(name) != name:
            raise UserError(f'"{name}" cannot be used as a table name.')
        if norm(name) in names:
            raise UserError(f'There is already a table called "{name}".', "Pick another name.")
        names.add(norm(name))
        if any(source not in nodes for source in node.get("inputs", [])):
            raise UserError(f'"{name}" is built from a table that no longer exists.')
    done: set[str] = set()

    def visit(nid: str, path: tuple[str, ...]) -> None:
        if nid in path:
            raise UserError(
                f'"{nodes[nid]["name"]}" would be built from itself.',
                None,
            )
        if nid not in done:
            for source in nodes[nid].get("inputs", []):
                visit(source, (*path, nid))
            done.add(nid)

    for nid in nodes:
        visit(nid, ())


def _carry_over(current: dict, restored: dict) -> None:
    """Keep what undo must not touch: id counters only grow, and layout and notes are not undo steps."""
    counters = restored.setdefault("seq", {})
    for kind, value in current.get("seq", {}).items():
        counters[kind] = max(counters.get(kind, 0), value)
    for nid, node in restored["nodes"].items():
        if nid in current["nodes"]:
            node["pos"], node["note"] = current["nodes"][nid].get("pos"), current["nodes"][nid].get("note", "")


class Case:
    """An open case (see the module docstring). Create with `Case.create`, reopen with `Case(folder)`."""

    def __init__(self, folder: Path) -> None:
        self.dir = Path(folder)
        self.id = self.dir.name
        self.lock = threading.RLock()
        self._lanes: dict[str, _Call] = {}  # the newest call on each lane, while it waits or runs
        self._lanes_lock = threading.Lock()
        self._own = threading.local()  # .calls: the lane calls the current thread is inside, by lane
        self.memo: dict[str, Any] = {}  # in-memory caches of other modules (engine, profile, ...); lost on restart
        meta = read_json(self.dir / "case.json")
        recipe = read_json(self.dir / "recipe.json") if (self.dir / "recipe.json").exists() else new_recipe()
        if not isinstance(meta, dict) or not isinstance(recipe, dict):
            raise NotFound("That EDA cannot be opened: its files are damaged.")
        self.meta: dict = meta
        self.recipe: dict = recipe
        self._blob = orjson.dumps(recipe)
        self._files: dict = read_json(self.dir / "files.json") or {"seq": {"file": 0}, "files": {}}
        history = read_json(self.dir / "history.json")
        history = history if isinstance(history, dict) else {}
        self._finish_save(history.get("saving"))
        self._pin_names()
        self._sweep_temporary()
        self._undo = self._stack(history.get("undo"))
        self._redo = self._stack(history.get("redo"))
        self._log: list[dict] = history.get("log") or []
        self._con: duckdb.DuckDBPyConnection | None = None

    @classmethod
    def create(cls, folder: Path, name: str) -> "Case":
        """Lay out a new, empty case folder and open it."""
        name = check_case_name(name)
        folder = Path(folder)
        (folder / "files").mkdir(parents=True)
        (folder / "docs").mkdir()
        stamp = now()
        write_json(folder / "recipe.json", new_recipe())
        write_json(folder / "history.json", {"undo": [], "redo": [], "log": []})
        write_json(folder / "files.json", {"seq": {"file": 0}, "files": {}})
        write_json(
            folder / "case.json",
            {"id": folder.name, "name": name, "created": stamp, "updated": stamp, "rev": 0, "tables": 0, "rows": 0},
        )
        return cls(folder)

    def _finish_save(self, saving: Any) -> None:
        """Finish a change that an earlier run of the app was stopped in the middle of: history.json
        was saved with it, recipe.json still holds the recipe it started from (see `_save`)."""
        unfinished = isinstance(saving, dict) and isinstance(saving.get("to"), dict)
        if not unfinished or saving.get("from") != _fingerprint(self._blob):
            return
        self.recipe, self._blob = saving["to"], orjson.dumps(saving["to"])
        try:
            write_json(self.dir / "recipe.json", self._blob)
            self.touch()  # a window that was open before the stop has not seen this recipe
        except OSError:  # a folder that cannot be written now: the case still opens as history.json has it
            log.warning("case %s: the change in progress when the app stopped could not be written out", self.id, exc_info=True)

    def _pin_names(self) -> None:
        """A recipe saved before SPEC 31 keeps the names of its aggregation columns (app/naming.py). Written out at
        once, so that recipe.json and the fingerprint of the next change agree."""
        recipe = orjson.loads(self._blob)
        if not pin_old_names(recipe):
            return
        self.recipe, self._blob = recipe, orjson.dumps(recipe)
        try:
            write_json(self.dir / "recipe.json", self._blob)
        except OSError:  # a folder that cannot be written now: the names are pinned in memory, and again at the next open
            log.warning("case %s: the names of old aggregation columns could not be written out", self.id, exc_info=True)

    def _sweep_temporary(self) -> None:
        """Remove the half-written files an app that was stopped left behind (see `_staged`). Nothing
        else writes here while a case is being opened."""
        for folder in (self.dir, self.dir / "docs"):
            for leftover in folder.glob(".*.json.*.tmp"):
                try:
                    leftover.unlink(missing_ok=True)
                except OSError:
                    pass

    # ------------------------------------------------------------ identity

    @property
    def name(self) -> str:
        return self.meta["name"]

    @property
    def rev(self) -> int:
        """Grows with every saved change, so a client can tell a newer state from an older one."""
        return self.meta.get("rev", 0)

    def summary(self) -> dict:
        return {"id": self.id, "name": self.meta["name"], "updated": self.meta["updated"]}

    def _check_rev(self) -> None:
        """Refuse the change about to be made when the request behind it has seen an older revision.
        Called under the lock before anything is written, so two changes made against the same
        revision cannot both land. A case that was deleted while the request was on its way is
        refused too, so nothing is written where it was."""
        self._check_there()
        seen = seen_rev.get()
        if seen is not None and seen.case_id == self.id and seen.rev != self.rev:
            raise stale_error(self.rev)

    def _check_there(self) -> None:
        if not (self.dir / "case.json").is_file():
            raise NotFound("That EDA no longer exists.", "Go back to the list of EDAs.")

    def touch(self) -> None:
        """Record that the case changed. A request that named the revision it has seen has now
        seen this one: the changes it goes on to make are its own."""
        with self.lock:
            self.meta = {**self.meta, "updated": now(), "rev": self.rev + 1}
            write_json(self.dir / "case.json", self.meta)
            seen = seen_rev.get()
            if seen is not None and seen.case_id == self.id:
                seen.rev = self.rev

    def rename(self, name: str) -> None:
        with self.lock:
            self._check_rev()
            self.meta = {**self.meta, "name": check_case_name(name)}
            self.touch()

    def set_size(self, tables: int, rows: int) -> None:
        """Remember how big the case is, for the case list (which never opens a database)."""
        with self.lock:
            if (self.meta.get("tables"), self.meta.get("rows")) != (tables, rows):
                self.meta = {**self.meta, "tables": tables, "rows": rows}
                write_json(self.dir / "case.json", self.meta)

    # ------------------------------------------------------------ database

    def _connect(self) -> duckdb.DuckDBPyConnection:
        path = self.dir / DATABASE_FILE

        def open_database() -> duckdb.DuckDBPyConnection:
            con = connect(str(path), temp_directory=str(self.dir / "tmp"))
            con.execute("CREATE SCHEMA IF NOT EXISTS x")
            return con

        try:
            return open_database()
        except duckdb.Error as error:
            problem = memory_problem(settings.MEMORY)
            if problem:  # the setting is at fault, not the file: the cache stays, and the user reads why nothing opens
                raise UserError(problem) from error
            if "Conflicting lock" in str(error) or "Could not set lock" in str(error):  # another running Auger has it open
                raise UserError(
                    "This EDA is open in another Auger on this computer.",
                    "Use that one, or stop it first.",
                    status=409,
                ) from error
            log.warning("case %s: db.duckdb cannot be read; starting an empty cache", self.id, exc_info=True)
            for leftover in (path, path.with_name(path.name + ".wal")):
                leftover.unlink(missing_ok=True)
            self.memo.clear()
            return open_database()

    def cursor(self) -> duckdb.DuckDBPyConnection:
        """A new cursor on the case's database, which is opened on first use."""
        with self.lock:
            if self._con is None:
                self._con = self._connect()
            return self._con.cursor()

    def discard_cache(self) -> None:
        """Throw db.duckdb away and forget what was known of it. Everything in it is made again
        from the recipe and the files under files/ the next time it is asked for."""
        with self.lock:
            if self._con is not None:
                try:
                    self._con.close()
                except duckdb.Error:
                    pass
                self._con = None
            path = self.dir / DATABASE_FILE
            for leftover in (path, path.with_name(path.name + ".wal")):
                leftover.unlink(missing_ok=True)
            self.memo.clear()

    @contextmanager
    def db(self, lane: str | None = None) -> Iterator[duckdb.DuckDBPyConnection]:
        """A fresh cursor, held under the case lock for the length of the block (see `_db` for
        lanes). When the database turns out to be damaged while the block runs (`sqlutil.damaged`:
        a block of db.duckdb fails its checksum, the file was cut short), the cache is thrown
        away and the block ends with a `UserError` (code "damaged") that says so: nothing is
        lost, and the same request made again builds what it needs from the files."""
        try:
            with self._db(lane) as cur:
                yield cur
        except duckdb.Error as error:
            if not damaged(error):
                raise
            log.warning("case %s: db.duckdb is damaged; starting an empty cache", self.id, exc_info=True)
            self.discard_cache()
            raise damaged_error() from error

    @contextmanager
    def _db(self, lane: str | None = None) -> Iterator[duckdb.DuckDBPyConnection]:
        """A fresh cursor, held under the case lock for the length of the block.

        With a lane (one of LANES) the block is the newest call on that lane: the older call still
        running on it is stopped first, before this one waits for the lock, and ends with
        `Cancelled`; this block ends that way itself once a newer call arrives - at once, without
        running, when one arrived before it got here (see `Lane`). A lane call made inside
        another one on the same lane, in the same thread, is part of it.

        Never build a table on the cursor of a lane (a stopped build would look like a failed
        one): `engine.ensure` and the other engine calls use a cursor of their own, also when
        they are called inside the block.
        """
        if lane is None:
            with self.lock:
                cur = self.cursor()
                try:
                    yield cur
                finally:
                    cur.close()
            return
        if getattr(lane, "seq", None) is None:
            lane = Lane.stamp(lane)  # a plain name: the call arrives now
        own = self._own.__dict__.setdefault("calls", {})
        call = own.get(lane)
        outermost = call is None
        if outermost:
            call = own[lane] = _Call(lane.seq)
            with self._lanes_lock:
                older = self._lanes.get(lane)
                if older is not None and older.seq > call.seq:
                    call.cancelled, older = True, None  # a call that arrived later is on the lane: this is the one replaced
                else:
                    self._lanes[lane] = call
                    self._stop(older)
        try:
            if call.cancelled:
                raise Cancelled(lane)  # before waiting for anything
            if outermost:  # the older call may start another statement while this one waits: stop that too
                while not self.lock.acquire(timeout=LANE_POLL_S):
                    with self._lanes_lock:
                        self._stop(older)
            else:
                self.lock.acquire()
            try:
                cur = self.cursor()
                try:
                    with self._lanes_lock:
                        if call.cancelled:
                            raise Cancelled(lane)
                        call.cursors.append(cur)
                    try:
                        yield cur
                    except Exception:
                        if call.cancelled:  # whatever the interrupted work raised, the call was replaced
                            raise Cancelled(lane) from None
                        raise
                    if call.cancelled:
                        raise Cancelled(lane)
                finally:
                    with self._lanes_lock:
                        if cur in call.cursors:
                            call.cursors.remove(cur)
                    cur.close()
            finally:
                self.lock.release()
        finally:
            if outermost:
                del own[lane]
                with self._lanes_lock:
                    if self._lanes.get(lane) is call:
                        del self._lanes[lane]

    @staticmethod
    def _stop(call: _Call | None) -> None:
        """Mark a lane call as replaced and interrupt what it is running. Called under the lanes
        lock, which the call holds while it adds or removes a cursor, so none is closed meanwhile."""
        if call is not None:
            call.cancelled = True
            for cur in call.cursors:
                cur.interrupt()

    def query(self, sql: str, params: list | None = None, lane: str | None = None) -> tuple[list[str], list[tuple]]:
        """Run one statement under the lock; returns (column names, rows).

        With a lane ("grid", "profile", "preview", "join", "explore") this call first stops the
        older call still running on the same lane, before waiting for the lock; that older call
        raises `errors.Cancelled` (the API answers it with a quiet 499). See `db`.
        """
        with self.db(lane) as cur:
            if params is None:
                cur.execute(sql)
            else:
                cur.execute(sql, params)
            names = [column[0] for column in cur.description or []]
            return names, cur.fetchall() if names else []

    def close(self) -> None:
        """Close the database. It reopens on the next use; tables and views live in the file."""
        with self.lock:
            if self._con is not None:
                self._con.close()
                self._con = None

    # ------------------------------------------------------------ recipe and history

    @staticmethod
    def _snapshot(label: str, blob: bytes, ts: str | None = None) -> dict:
        """One undo/redo entry. The recipe is kept as JSON bytes: cheap to hold, write and compare."""
        return {"label": label, "ts": ts or now(), "blob": blob}

    @classmethod
    def _stack(cls, entries: Any) -> list[dict]:
        """Snapshots as loaded from history.json; entries that cannot be read are left out."""
        usable = [e for e in entries or [] if isinstance(e, dict) and "label" in e and "recipe" in e]
        return [cls._snapshot(e["label"], orjson.dumps(e["recipe"]), e.get("ts")) for e in usable]

    def _save(self, recipe: dict, blob: bytes, history: tuple[list, list, list] | None = None) -> None:
        """Write the new state to disk, then swap it in; a failed write leaves memory untouched.
        `history` is the new (undo, redo, log), or None when the change is not an undo step.

        The recipe is written out in full first, under a temporary name, so a disk that is full
        fails here, before anything changed. The history then goes in place carrying "saving":
        the recipe this change starts from (its fingerprint) and the one it leads to. Putting the
        recipe in place is the last step; a stop before it is finished by `_finish_save`."""
        staged = _staged(self.dir / "recipe.json", blob)
        try:
            if history is not None:
                undo, redo, log_ = history
                packed = {
                    key: [{"label": e["label"], "ts": e["ts"], "recipe": orjson.Fragment(e["blob"])} for e in entries]
                    for key, entries in (("undo", undo), ("redo", redo))
                }
                saving = {"from": _fingerprint(self._blob), "to": orjson.Fragment(blob)}
                write_json(self.dir / "history.json", {**packed, "log": log_, "saving": saving})
            os.replace(staged, self.dir / "recipe.json")
        except BaseException:
            staged.unlink(missing_ok=True)
            raise
        self.recipe, self._blob = recipe, blob
        if history is not None:
            self._undo, self._redo, self._log = history
        self.touch()

    def commit(self, label: str, mutate: Callable[[dict], Any], *, undoable: bool = True) -> Any:
        """Change the recipe.

        Runs `mutate` on a copy, validates the graph (names, cycles, inputs exist), saves it
        atomically, pushes the previous recipe on the undo stack and clears redo. Returns what
        `mutate` returned; a `mutate` that raises changes nothing. `undoable=False` saves without
        an undo step or a log entry (layout and notes).
        """
        with self.lock:
            self._check_rev()
            draft = orjson.loads(self._blob)
            result = mutate(draft)
            validate_graph(draft)
            blob = orjson.dumps(draft)
            if blob == self._blob:
                return result
            if not undoable:
                self._save(draft, blob)
                return result
            undo = [*self._undo, self._snapshot(label, self._blob)][-HISTORY_MAX:]
            while len(undo) > 1 and sum(len(entry["blob"]) for entry in undo) > HISTORY_MAX_BYTES:
                undo = undo[1:]
            self._save(draft, blob, (undo, [], self._logged(label)))
            return result

    def _logged(self, label: str) -> list[dict]:
        return [*self._log, {"ts": now(), "label": label}][-LOG_MAX:]

    def _travel(self, back: bool) -> str | None:
        """Swap the recipe with the top of the undo (or redo) stack; returns that step's label."""
        with self.lock:
            source, target = (self._undo, self._redo) if back else (self._redo, self._undo)
            self._check_rev()
            if not source:
                return None
            entry = source[-1]
            recipe = orjson.loads(entry["blob"])
            pin_old_names(recipe)  # an undo step saved before SPEC 31 keeps its names too
            _carry_over(self.recipe, recipe)
            source, target = source[:-1], [*target, self._snapshot(entry["label"], self._blob)]
            undo, redo = (source, target) if back else (target, source)
            word = "Undid" if back else "Redid"
            self._save(recipe, orjson.dumps(recipe), (undo, redo, self._logged(f"{word}: {entry['label']}")))
            return entry["label"]

    def undo(self) -> str | None:
        """Go back one step; returns its label, or None when there is nothing to undo."""
        return self._travel(back=True)

    def redo(self) -> str | None:
        return self._travel(back=False)

    def history_info(self) -> dict:
        with self.lock:
            return {
                "can_undo": bool(self._undo),
                "undo_label": self._undo[-1]["label"] if self._undo else None,
                "can_redo": bool(self._redo),
                "redo_label": self._redo[-1]["label"] if self._redo else None,
            }

    def log(self) -> list[dict]:
        """Every committed action as {"ts", "label"}, oldest first, undos and redos included."""
        with self.lock:
            return list(self._log)

    def next_id(self, doc: dict, kind: str) -> str:
        """The next id of a kind ("node", "step", "file", ...). The counter lives in the document
        that owns the things, so call this on the copy being changed; ids are never reused."""
        seq = doc.setdefault("seq", {})
        seq[kind] = int(seq.get(kind, 0)) + 1
        return f"{ID_PREFIX[kind]}{seq[kind]}"

    # ------------------------------------------------------------ files registry and documents

    @property
    def files(self) -> dict:
        """The uploaded files registry: {file id: {"id", "name", "size", "sha256", "sheets", ...}}."""
        return self._files["files"]

    def update_files(self, mutate: Callable[[dict], Any]) -> Any:
        """Change the registry document {"seq": {"file": n}, "files": {...}} through `mutate`, which
        gets a copy. Saved atomically; not undoable (files are raw data, not part of the recipe)."""
        with self.lock:
            self._check_rev()
            draft = orjson.loads(orjson.dumps(self._files))
            result = mutate(draft)
            write_json(self.dir / "files.json", draft)
            self._files = draft
            self.touch()
            return result

    def _doc_path(self, name: str) -> Path:
        if name not in DOC_NAMES:
            raise NotFound(f'There is no document called "{name}".')
        return self.dir / "docs" / f"{name}.json"

    def get_doc(self, name: str) -> dict:
        """One of the autosaved documents (notes, charts, deck, ui); {} until it is first saved."""
        with self.lock:
            doc = read_json(self._doc_path(name))
            return doc if isinstance(doc, dict) else {}

    def put_doc(self, name: str, data: dict) -> None:
        """Save one of the documents. It does not move the revision and is never refused for an
        old one (see the module docstring): notes typed in one window cannot make another stale."""
        if not isinstance(data, dict):
            raise UserError("A document must be a JSON object.")
        with self.lock:
            self._check_there()
            write_json(self._doc_path(name), data)
            if name != "ui":  # where panels sit is not a change to the case
                self.meta = {**self.meta, "updated": now()}
                write_json(self.dir / "case.json", self.meta)
