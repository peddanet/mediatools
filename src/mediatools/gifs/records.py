"""The table ``gifs`` in a folder's shrink database."""
from __future__ import annotations

import contextlib
import hashlib
import os
import sqlite3
from collections.abc import Iterator
from datetime import datetime

from mediatools.shrink.database import ShrinkDatabase


class GifRecords:
    """Remembers per folder which GIFs became videos.

    The rows live in the folder's shrink database (the file named by
    ``[shrink] db_name``), in a table of their own; the shrink tables are not
    touched. Statuses:

    * ``converted`` - ``x.mp4`` exists and passed the checks, the GIF is
      still there,
    * ``committed`` - the GIF was removed (or replaced by a link to the
      video),
    * ``small``, ``still`` (a single image, since 1.31.0), ``transparent``,
      ``larger``, ``failed``, ``taken`` - not converted;
      ``reason`` says why (``taken``: an ``x.mp4`` exists that failed the
      check of :meth:`GifConverter.adopt` - ``taken: checked, ...`` - or was
      not checked yet by a release before 1.30.0); a ``converted`` row with
      the reason ``adopted: ...`` took over an existing ``x.mp4`` (since 1.30.0),
    * ``rejected`` - the video was rejected in the review and deleted, the
      GIF stays and is not converted again while it is unchanged (since 1.28.0).

    Schema::

        CREATE TABLE gifs (name text NOT NULL PRIMARY KEY, size integer, sha256 text,
                           video text, video_size integer, status text, reason text, at text)

    Attributes:
        directory: Folder of the GIFs.
        database: The folder's shrink database.
    """

    SCHEMA = ("CREATE TABLE IF NOT EXISTS gifs (name text NOT NULL PRIMARY KEY, size integer, "
              "sha256 text, video text, video_size integer, status text, reason text, at text)")
    COLUMNS = ("name", "size", "sha256", "video", "video_size", "status", "reason", "at")

    def __init__(self, directory: str, db_name: str | None = None):
        """Bind the records to a folder.

        Args:
            directory: Folder of the GIFs.
            db_name: Database file name; the shrink default if None.
        """
        self.directory = directory
        self.database = ShrinkDatabase(directory, name=db_name)

    @staticmethod
    def sha256(path: str) -> str:
        """SHA-256 of a file.

        Args:
            path: File.

        Returns:
            Hex digest.
        """
        digest = hashlib.sha256()
        with open(path, "rb") as handle:
            for block in iter(lambda: handle.read(1 << 20), b""):
                digest.update(block)
        return digest.hexdigest()

    @contextlib.contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        """Open the database for one transaction, creating the table.

        Yields:
            Open connection.
        """
        self.database.ensure()
        conn = sqlite3.connect(self.database.path, timeout=30)
        try:
            with conn:
                conn.execute(self.SCHEMA)
                yield conn
        finally:
            conn.close()

    def all(self) -> dict[str, dict]:
        """Read every row.

        Returns:
            Rows by GIF name; empty if there is no database or no table.
        """
        if not self.database.exists():
            return {}
        conn = sqlite3.connect(ShrinkDatabase.readonly_uri(self.database.path), uri=True, timeout=30)
        try:
            rows = conn.execute(f"SELECT {', '.join(self.COLUMNS)} FROM gifs").fetchall()  # nosec B608
        except sqlite3.OperationalError:
            return {}
        finally:
            conn.close()
        return {row[0]: dict(zip(self.COLUMNS, row)) for row in rows}

    def put(self, name: str, **values) -> None:
        """Insert or replace one row.

        Args:
            name: GIF file name.
            **values: Column values; missing columns stay empty, ``at`` is now.
        """
        row = {column: values.get(column) for column in self.COLUMNS}
        row["name"] = name
        row["at"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        with self._connect() as conn:
            conn.execute(f"INSERT OR REPLACE INTO gifs ({', '.join(self.COLUMNS)}) "  # nosec B608
                         f"VALUES ({', '.join('?' for _ in self.COLUMNS)})", [row[c] for c in self.COLUMNS])

    def set_status(self, name: str, status: str, reason: str = "") -> None:
        """Change the status of an existing row.

        Args:
            name: GIF file name.
            status: New status.
            reason: New reason.
        """
        with self._connect() as conn:
            conn.execute("UPDATE gifs SET status = ?, reason = ?, at = ? WHERE name = ?",
                         (status, reason, datetime.now().strftime("%Y-%m-%d %H:%M:%S"), name))

    @staticmethod
    def video_name(gif_name: str) -> str:
        """Name of the video that replaces a GIF.

        Args:
            gif_name: ``x.gif``.

        Returns:
            ``x.mp4``.
        """
        return os.path.splitext(gif_name)[0] + ".mp4"
