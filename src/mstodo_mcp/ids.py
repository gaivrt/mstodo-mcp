"""Short, stable handles for Microsoft Graph task ids.

A Graph task id is 100+ characters long. Agents only ever see a short handle such as
``hcjj4``; this module maps handles back to ``(list_id, task_id)`` in a small SQLite file
that several server processes may share.
"""

import hashlib
import sqlite3
import threading
from collections.abc import Iterable, Iterator
from contextlib import contextmanager
from pathlib import Path

_LETTERS = "abcdefghjkmnpqrstuvwxyz"  # no i, l, o
_ALPHABET = _LETTERS + "23456789"  # no 0, 1
_MIN_LENGTH = 5
_BUSY_TIMEOUT_SECONDS = 10.0

_SCHEMA = """
CREATE TABLE IF NOT EXISTS tasks (
    handle  TEXT PRIMARY KEY,
    list_id TEXT NOT NULL,
    task_id TEXT NOT NULL UNIQUE
)
"""


class UnknownTask(LookupError):
    """No task is registered under the given handle or task id."""


def _unknown(ref: str) -> UnknownTask:
    return UnknownTask(f"Unknown task {ref!r}. Run find_tasks to look it up first.")


def _spell(task_id: str) -> str:
    """Spell sha256(task_id) in the handle alphabet: one character per byte, a letter first."""
    digest = hashlib.sha256(task_id.encode()).digest()
    first = _LETTERS[digest[0] % len(_LETTERS)]
    return first + "".join(_ALPHABET[byte % len(_ALPHABET)] for byte in digest[1:])


def _register(db: sqlite3.Connection, list_id: str, task_id: str) -> str:
    """Return the task's handle within the caller's transaction, creating it on first sight."""
    row = db.execute("SELECT handle, list_id FROM tasks WHERE task_id = ?", (task_id,)).fetchone()
    if row is not None:
        handle, known_list_id = row
        if known_list_id != list_id:
            db.execute("UPDATE tasks SET list_id = ? WHERE handle = ?", (list_id, handle))
        return handle
    spelling = _spell(task_id)
    for length in range(_MIN_LENGTH, len(spelling) + 1):
        handle = spelling[:length]
        taken = db.execute("SELECT 1 FROM tasks WHERE handle = ?", (handle,)).fetchone()
        if not taken:
            db.execute(
                "INSERT INTO tasks (handle, list_id, task_id) VALUES (?, ?, ?)",
                (handle, list_id, task_id),
            )
            return handle
    raise RuntimeError(f"Every handle derived from task id {task_id!r} is already taken.")


class IdStore:
    """Persistent mapping between handles and ``(list_id, task_id)``.

    One store may be used from several threads (the MCP SDK runs synchronous tools on
    worker threads) and several stores may share one file.
    """

    def __init__(self, path: Path | str) -> None:
        if str(path) != ":memory:":
            Path(path).parent.mkdir(parents=True, exist_ok=True)
        # isolation_level=None: no implicit transactions, _transaction() opens them itself.
        self._db = sqlite3.connect(
            path, timeout=_BUSY_TIMEOUT_SECONDS, isolation_level=None, check_same_thread=False
        )
        self._lock = threading.Lock()
        with self._transaction() as db:
            db.execute(_SCHEMA)

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        """Run one short write transaction: committed on success, rolled back on error."""
        with self._lock, self._db:
            # IMMEDIATE takes the write lock up front, waiting out other processes.
            self._db.execute("BEGIN IMMEDIATE")
            yield self._db

    def handle_for(self, list_id: str, task_id: str) -> str:
        """Return the task's handle, creating it on first sight and tracking list changes."""
        return self.handles_for([(list_id, task_id)])[0]

    def handles_for(self, tasks: Iterable[tuple[str, str]]) -> list[str]:
        """Return the handle of every ``(list_id, task_id)``, in input order.

        The whole batch is one transaction: one commit however many tasks are new, and either
        all of them are registered or, on an error, none.
        """
        pairs = list(tasks)  # consume the input before taking the write lock
        with self._transaction() as db:
            return [_register(db, list_id, task_id) for list_id, task_id in pairs]

    def resolve(self, ref: str) -> tuple[str, str]:
        """Return ``(list_id, task_id)`` for a handle (any case) or a registered task id."""
        ref = ref.strip()
        with self._lock:
            row = self._db.execute(
                "SELECT list_id, task_id FROM tasks WHERE handle = ? OR task_id = ?",
                (ref.lower(), ref),
            ).fetchone()
        if row is None:
            raise _unknown(ref)
        return row[0], row[1]

    def rebind(self, handle: str, list_id: str, task_id: str) -> None:
        """Point an existing handle at another task, e.g. the copy that replaces a moved task."""
        handle = handle.strip().lower()
        with self._transaction() as db:
            # The new task may have been listed already and so hold a handle of its own.
            db.execute("DELETE FROM tasks WHERE task_id = ? AND handle != ?", (task_id, handle))
            updated = db.execute(
                "UPDATE tasks SET list_id = ?, task_id = ? WHERE handle = ?",
                (list_id, task_id, handle),
            ).rowcount
            if not updated:
                raise _unknown(handle)

    def forget(self, handle: str) -> None:
        """Drop a handle, e.g. after its task was deleted. Unknown handles are ignored."""
        with self._transaction() as db:
            db.execute("DELETE FROM tasks WHERE handle = ?", (handle.strip().lower(),))

    def clear(self) -> None:
        """Drop every handle: they belong to an account that is no longer the one signed in."""
        with self._transaction() as db:
            db.execute("DELETE FROM tasks")

    def close(self) -> None:
        """Close the underlying database connection."""
        with self._lock:
            self._db.close()
