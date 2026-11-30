"""Per-directory SQLite database of already shrunk files."""
from __future__ import annotations

import contextlib
import os
import pathlib
import shutil
import sqlite3
from collections.abc import Iterator
from datetime import datetime


class ShrinkDatabase:
    """The shrink database file of one directory.

    One database exists per directory that contains videos. A row means
    "this file has been processed" - shrunk by ``mediatools shrink`` or an
    earlier tool, or found to be HEVC already - regardless of the codec.

    **Matching is by file name within the directory**, not by the stored
    absolute path: the database describes the files of its own directory,
    and the collection may have been moved or renamed since the row was
    written (the stored path then still points to the old location). The
    stored size is compared only to report rows whose file has changed
    since (:meth:`status` returns ``changed``); such files still count as
    processed, so nothing is encoded twice.

    The file name is configurable (``[shrink] db_name``, default
    ``shrink.db``); ``mediatools rename-db`` renames databases created under
    another name. Databases with an early schema (no PRIMARY KEY) are backed
    up and migrated on first use.

    **One file per directory.** Because rows are matched by file name, a
    database file that several directories share (hard links, e.g. made by
    a deduplication tool, or a copied file) mixes their rows: a file counts
    as shrunk or failed because a file of the same name in *another*
    directory was. :meth:`own` repairs that: a shared file is replaced, for
    this directory only, by a new file with the rows of this directory, and
    rows of other directories are removed. The table ``meta`` remembers the
    directory a file belongs to, so the check costs one ``stat`` and one
    query afterwards.

    Videos that could not be shrunk are kept apart in a second table, so
    ``files`` keeps its meaning ("processed") for every tool that reads it.
    A failure counts only while the file has the recorded size; a changed
    file is tried again. Older tools ignore the extra table.

    Schema::

        CREATE TABLE files (path text NOT NULL PRIMARY KEY,
                            size integer, modified text)
        CREATE TABLE failures (name text NOT NULL PRIMARY KEY, size integer,
                               status text, reason text, at text)
        CREATE TABLE meta (key text NOT NULL PRIMARY KEY, value text)

    ``mediatools gif`` adds a table ``gifs`` (see ``GifRecords``); a
    rebuild keeps it.

    Attributes:
        name: File name of the database.
        path: Absolute path of the database file.
        log: Optional logger.
        migrated_backup: Path of the backup made during a migration, if any.
    """

    NAME = "shrink.db"
    SCHEMA = ("CREATE TABLE IF NOT EXISTS files "
              "(path text NOT NULL PRIMARY KEY, size integer, modified text)")
    GROWTH = 1.2
    FAILURES = ("CREATE TABLE IF NOT EXISTS failures (name text NOT NULL PRIMARY KEY, "
                "size integer, status text, reason text, at text)")
    META = "CREATE TABLE IF NOT EXISTS meta (key text NOT NULL PRIMARY KEY, value text)"

    def __init__(self, directory: str, logger=None, name: str | None = None):
        """Bind the object to a directory.

        Args:
            directory: Directory whose database is handled.
            logger: Optional :class:`logging.Logger`.
            name: Database file name; :attr:`NAME` if None.
        """
        self.name = name or self.NAME
        self.path = os.path.join(directory, self.name)
        self.log = logger
        self.migrated_backup: str | None = None
        self._index: dict[str, set[int]] | None = None
        self._failures: dict[str, tuple[int, str]] | None = None

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def readonly_uri(path: str) -> str:
        """Return the SQLite URI that opens a file read-only.

        The path is percent-encoded: a bare ``file:<path>?mode=ro`` breaks
        on ``%`` (decoded as an escape: "unable to open database file") and
        on ``#`` or ``?`` (SQLite cuts the path there, opens - and may
        create - another file, without ``mode=ro``) (fixed in 1.28.2).

        Args:
            path: Database file.

        Returns:
            ``file:///...?mode=ro``, for ``sqlite3.connect(..., uri=True)``.
        """
        return pathlib.Path(os.path.abspath(path)).as_uri() + "?mode=ro"

    @staticmethod
    def mtime_text(path: str) -> str:
        """Format the mtime of a file as stored in the database.

        Args:
            path: File whose mtime is read.

        Returns:
            Local time ``YYYY-MM-DD HH:MM:SS``.
        """
        return datetime.fromtimestamp(os.path.getmtime(path)).strftime("%Y-%m-%d %H:%M:%S")

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open the database for one transaction and always close it.

        ``with sqlite3.connect(...)`` alone only commits or rolls back; it
        does not close the connection. This wrapper does both.

        Yields:
            Open connection; the 30 s busy timeout covers a GUI holding a lock.
        """
        conn = sqlite3.connect(self.path, timeout=30)
        try:
            with conn:
                yield conn
        finally:
            conn.close()

    def exists(self) -> bool:
        """Tell whether the database file exists.

        Returns:
            True if the file exists.
        """
        return os.path.exists(self.path)

    # -- lifecycle -------------------------------------------------------
    def ensure(self) -> None:
        """Create the database or migrate an old schema; add the failures table.

        A new database also gets ``meta`` with its directory.
        """
        new = not self.exists()
        self._ensure_files()
        with self._connect() as conn:
            conn.execute(self.FAILURES)
            if new:
                conn.execute(self.META)
                conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('directory', ?)",
                             (self.directory,))

    def _ensure_files(self) -> None:
        """Create the files table or migrate an old schema."""
        if not self.exists():
            with self._connect() as conn:
                conn.execute(self.SCHEMA)
            return
        with self._connect() as conn:
            row = conn.execute("SELECT sql FROM sqlite_master "
                               "WHERE type='table' AND name='files'").fetchone()
        if row is None:
            # file exists but has no table yet
            with self._connect() as conn:
                conn.execute(self.SCHEMA)
            return
        if "PRIMARY KEY" not in row[0].upper():
            self._migrate()

    def _migrate(self) -> None:
        """Back up the file and rebuild the table with a PRIMARY KEY.

        Duplicate paths keep the most recently inserted row; rows without a
        path are dropped.
        """
        backup = self.path + ".bak_" + datetime.now().strftime("%Y-%m-%d_%H-%M-%S")
        shutil.copy2(self.path, backup)
        with self._connect() as conn:
            conn.executescript("""
                BEGIN;
                CREATE TABLE files_new (path text NOT NULL PRIMARY KEY,
                                        size integer, modified text);
                INSERT OR REPLACE INTO files_new
                  SELECT path, size, modified FROM files
                  WHERE path IS NOT NULL ORDER BY rowid;
                DROP TABLE files;
                ALTER TABLE files_new RENAME TO files;
                COMMIT;""")
        self.migrated_backup = backup
        if self.log:
            self.log.warning("migrated old schema of %s (backup %s)", self.path, backup)

    # -- queries ---------------------------------------------------------
    def index(self) -> dict[str, set[int]]:
        """Return the recorded file names with their sizes (cached).

        Returns:
            Mapping file name (last path component of the stored path) to
            the set of recorded sizes; empty if no database exists.
        """
        if self._index is None:
            self._index = {}
            for row_path, size, _modified in self.rows():
                name = os.path.basename(row_path)
                self._index.setdefault(name, set()).add(int(size or 0))
        return self._index

    def status(self, file_path: str) -> str:
        """Classify a file against the database.

        Args:
            file_path: Absolute path of a video in this directory.

        Returns:
            ``done`` (name and size recorded), ``regrown`` (name recorded,
            but the file is now at least :attr:`GROWTH` times as large as
            every recorded size - typically an original restored over its
            shrunk version), ``changed`` (name recorded with another size;
            counts as processed) or ``todo``.
        """
        sizes = self.index().get(os.path.basename(file_path))
        if sizes is None:
            return "todo"
        size = os.path.getsize(file_path)
        if size in sizes:
            return "done"
        return "regrown" if size >= self.GROWTH * max(sizes) else "changed"

    def is_done(self, file_path: str) -> bool:
        """Tell whether a file counts as processed.

        Args:
            file_path: Absolute path of the video.

        Returns:
            True if its name is recorded (see :meth:`status`); a ``regrown``
            file counts as processed here - the planner decides with a codec
            check whether it is encoded again.
        """
        return self.status(file_path) != "todo"

    def record(self, file_path: str) -> None:
        """Insert or update the row of a file with its current size and mtime.

        Args:
            file_path: Absolute path of the video.
        """
        size = os.path.getsize(file_path)
        mtime = self.mtime_text(file_path)
        with self._connect() as conn:
            conn.execute("INSERT INTO files (path, size, modified) VALUES (?, ?, ?) "
                         "ON CONFLICT(path) DO UPDATE SET size=excluded.size, "
                         "modified=excluded.modified", (file_path, size, mtime))
        if self._index is not None:
            self._index.setdefault(os.path.basename(file_path), set()).add(size)
        if self.log:
            self.log.debug("DB record: %s (size=%i, modified=%s)", file_path, size, mtime)

    def record_failure(self, file_path: str, status: str, reason: str) -> None:
        """Note that a file could not be shrunk (call :meth:`ensure` first).

        Args:
            file_path: Absolute path of the video.
            status: ``FAILED``, ``BROKEN`` or ``LARGER``.
            reason: Short cause.
        """
        name = os.path.basename(file_path)
        size = os.path.getsize(file_path)
        when = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.execute("INSERT INTO failures (name, size, status, reason, at) "
                         "VALUES (?, ?, ?, ?, ?) ON CONFLICT(name) DO UPDATE SET "
                         "size=excluded.size, status=excluded.status, "
                         "reason=excluded.reason, at=excluded.at",
                         (name, size, status, reason, when))
        if self._failures is not None:
            self._failures[name] = (size, status)
        if self.log:
            self.log.debug("DB failure: %s (%s, %s)", file_path, status, reason)

    def failure(self, file_path: str) -> str | None:
        """Return the recorded failure status of a file of unchanged size.

        Args:
            file_path: Absolute path of a video in this directory.

        Returns:
            ``FAILED`` or ``BROKEN`` if the file is recorded as failed with
            its current size, otherwise None.
        """
        entry = self.failures().get(os.path.basename(file_path))
        if entry is None or entry[0] != os.path.getsize(file_path):
            return None
        return entry[1]

    def failures(self) -> dict[str, tuple[int, str]]:
        """Return the recorded failures (cached).

        Returns:
            Mapping file name to ``(size, status)``; empty if the database
            or its failures table does not exist.
        """
        if self._failures is None:
            self._failures = {}
            if self.exists():
                try:
                    with self._connect() as conn:
                        rows = conn.execute("SELECT name, size, status FROM failures").fetchall()
                except sqlite3.OperationalError:
                    rows = []                        # database of an older version
                self._failures = {name: (int(size or 0), status) for name, size, status in rows}
        return self._failures

    def failure_reason(self, name: str) -> str | None:
        """Return the recorded reason of a failure.

        Args:
            name: File name in this directory.

        Returns:
            The reason text, or None if no failure is recorded.
        """
        if name not in self.failures():
            return None
        with self._connect() as conn:
            row = conn.execute("SELECT reason FROM failures WHERE name = ?", (name,)).fetchone()
        return row[0] if row else None

    def clear_failure(self, file_path: str) -> None:
        """Forget a recorded failure, e.g. after a successful retry.

        Args:
            file_path: Absolute path of the video.
        """
        name = os.path.basename(file_path)
        if name not in self.failures():
            return
        with self._connect() as conn:
            conn.execute("DELETE FROM failures WHERE name = ?", (name,))
        self.failures().pop(name, None)

    # -- one file per directory -----------------------------------------
    @property
    def directory(self) -> str:
        """Return the directory this database belongs to.

        Returns:
            Absolute directory of the database file.
        """
        return os.path.dirname(os.path.abspath(self.path))

    def links(self) -> int:
        """Return the number of hard links of the database file.

        Returns:
            ``st_nlink``; 0 if the file does not exist.
        """
        try:
            return os.stat(self.path).st_nlink
        except OSError:
            return 0

    def owner(self) -> str | None:
        """Return the directory stored in the table ``meta``.

        Returns:
            The stored directory, or None (no file, no table or no entry).
        """
        if not self.exists():
            return None
        try:
            with self._connect() as conn:
                row = conn.execute("SELECT value FROM meta WHERE key = 'directory'").fetchone()
        except sqlite3.OperationalError:
            return None
        return row[0] if row else None

    def foreign(self, keys: dict[str, tuple[int, int] | None] | None = None) -> dict[str, list]:
        """Find rows that belong to other directories (reads only).

        A ``files`` row is foreign when its stored path lies in another
        directory that exists (a row whose directory no longer exists is
        kept: the collection may have been moved). A ``failures`` row is
        foreign when no file of that name exists in this directory.

        Args:
            keys: Cache of ``(st_dev, st_ino)`` per directory path, shared
                between calls to save ``stat`` calls; a new one if None.

        Returns:
            ``files`` (foreign stored paths), ``failures`` (foreign names),
            ``hidden`` (names of files in this directory that counted as
            shrunk only because of a foreign row).
        """
        keys = {} if keys is None else keys
        mine = self._dir_key(self.directory, keys)
        own_names, foreign_files = set(), []
        for row_path, _size, _modified in self.rows():
            if self._dir_key(os.path.dirname(row_path), keys) in (None, mine):
                own_names.add(os.path.basename(row_path))
            else:
                foreign_files.append(row_path)
        hidden = sorted(name for name in {os.path.basename(p) for p in foreign_files} - own_names
                        if os.path.isfile(os.path.join(self.directory, name)))
        foreign_failures = [name for name in self.failures()
                            if not os.path.exists(os.path.join(self.directory, name))]
        return {"files": foreign_files, "failures": foreign_failures, "hidden": hidden}

    @staticmethod
    def _dir_key(path: str, keys: dict[str, tuple[int, int] | None]) -> tuple[int, int] | None:
        """Return ``(st_dev, st_ino)`` of a directory (cached).

        Args:
            path: Directory path.
            keys: Cache.

        Returns:
            The identity, or None if the directory does not exist.
        """
        if path not in keys:
            try:
                info = os.stat(path)
                keys[path] = (info.st_dev, info.st_ino) if os.path.isdir(path) else None
            except OSError:
                keys[path] = None
        return keys[path]

    def own(self, keys: dict[str, tuple[int, int] | None] | None = None) -> dict | None:
        """Give this directory a database file of its own, without foreign rows.

        Nothing happens if the file does not exist, or if it has a single
        hard link and ``meta`` already names this directory. A file with
        several hard links is not changed: a new file with the rows of this
        directory replaces this directory's name only (the other
        directories keep the old file until they are repaired themselves).
        A single file is cleaned in place. Both cases are logged.

        Args:
            keys: Directory identity cache, see :meth:`foreign`.

        Returns:
            None if nothing had to be done, otherwise ``links`` (hard links
            before), ``files``, ``failures`` and ``hidden`` (counts).
        """
        links = self.links()
        if links == 0 or (links == 1 and self.owner() == self.directory):
            return None
        found = self.foreign(keys)
        if links > 1:
            self._rebuild(set(found["files"]), set(found["failures"]))
        else:
            with self._connect() as conn:
                conn.executemany("DELETE FROM files WHERE path = ?", [(p,) for p in found["files"]])
                with contextlib.suppress(sqlite3.OperationalError):
                    conn.executemany("DELETE FROM failures WHERE name = ?",
                                     [(n,) for n in found["failures"]])
                conn.execute(self.META)
                conn.execute("INSERT OR REPLACE INTO meta (key, value) VALUES ('directory', ?)",
                             (self.directory,))
        self._index = None
        self._failures = None
        result = {"links": links, "files": len(found["files"]),
                  "failures": len(found["failures"]), "hidden": len(found["hidden"])}
        if self.log and (links > 1 or result["files"] or result["failures"]):
            self.log.warning("database %s: %s; removed %i 'done' row(s) and %i failure row(s) of "
                             "other directories, %i file(s) here are no longer taken as shrunk",
                             self.path, f"was shared by {links} directories (hard links), now "
                             "a file of its own" if links > 1 else "held rows of other directories",
                             result["files"], result["failures"], result["hidden"])
        return result

    def _rebuild(self, foreign_files: set[str], foreign_failures: set[str]) -> None:
        """Replace this directory's name of a shared file by a new file.

        The new file is written next to the old one and renamed over this
        directory's name; the other hard links keep the old file.

        Args:
            foreign_files: Stored paths to leave out.
            foreign_failures: Failure names to leave out.
        """
        files = [row for row in self.rows() if row[0] not in foreign_files]
        failures: list[tuple] = []
        with contextlib.suppress(sqlite3.OperationalError), self._connect() as conn:
            failures = [row for row in conn.execute(
                "SELECT name, size, status, reason, at FROM failures").fetchall()
                if row[0] not in foreign_failures]
        gifs: list[tuple] = []
        gifs_schema = ""
        with contextlib.suppress(sqlite3.OperationalError), self._connect() as conn:
            found = conn.execute("SELECT sql FROM sqlite_master WHERE type = 'table' AND name = 'gifs'").fetchone()
            if found:
                gifs_schema = found[0]
                gifs = conn.execute("SELECT * FROM gifs").fetchall()
        tmp = f"{self.path}.own-{os.getpid()}"
        with contextlib.suppress(FileNotFoundError):
            os.remove(tmp)
        conn = sqlite3.connect(tmp)
        try:
            with conn:
                conn.execute(self.SCHEMA)
                conn.execute(self.FAILURES)
                conn.execute(self.META)
                conn.executemany("INSERT OR REPLACE INTO files (path, size, modified) VALUES (?, ?, ?)",
                                 files)
                conn.executemany("INSERT OR REPLACE INTO failures (name, size, status, reason, at) "
                                 "VALUES (?, ?, ?, ?, ?)", failures)
                conn.execute("INSERT INTO meta (key, value) VALUES ('directory', ?)", (self.directory,))
                if gifs_schema:
                    conn.execute(gifs_schema)
                    if gifs:
                        marks = ", ".join("?" * len(gifs[0]))
                        conn.executemany(f"INSERT INTO gifs VALUES ({marks})", gifs)  # nosec B608 - only ? marks
        finally:
            conn.close()
        with open(tmp, "rb") as handle:
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)

    def rows(self) -> list[tuple]:
        """Return all rows (for reports and tests).

        Returns:
            List of ``(path, size, modified)``; empty if no database exists.
        """
        if not self.exists():
            return []
        with self._connect() as conn:
            return conn.execute("SELECT path, size, modified FROM files").fetchall()
