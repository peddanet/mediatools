"""Find out which downloader, if any, manages a folder."""
from __future__ import annotations

import contextlib
import os
import sqlite3

from mediatools.shrink.database import ShrinkDatabase


class OriginFinder:
    """Classifies folders by the downloader database found above them.

    A downloader keeps a database near the folders it fills. This class
    looks at the folder and every parent up to the root, in each of them at
    the database files it holds and at those of its direct subfolders
    (hidden ones included, e.g. ``Metadata/`` or ``.something/``). The
    nearest database decides:

    * ``medias`` - a table ``medias`` with the columns ``filename`` and
      ``downloaded``; this downloader keeps track by its database,
    * ``campaign`` - the tables ``campaign`` and ``post_tier``; whether this
      downloader also looks at the files is not known,
    * ``plain`` - no downloader database: files collected by hand.

    Databases are opened read-only; results are cached per folder.

    Attributes:
        root: Highest folder that is looked at.
    """

    MEDIAS = "medias"
    CAMPAIGN = "campaign"
    PLAIN = "plain"
    SUFFIXES = (".db", ".sqlite", ".sqlite3")

    def __init__(self, root: str):
        """Bind the finder to a tree.

        Args:
            root: Highest folder that is looked at.
        """
        self.root = os.path.abspath(root)
        self._kind: dict[str, str] = {}
        self._own: dict[str, str | None] = {}

    @classmethod
    def classify(cls, path: str) -> str | None:
        """Tell which downloader wrote a database file.

        Args:
            path: SQLite file.

        Returns:
            ``medias``, ``campaign`` or None (not a downloader database).
        """
        try:
            with open(path, "rb") as handle:
                if handle.read(16) != b"SQLite format 3\x00":
                    return None
            conn = sqlite3.connect(ShrinkDatabase.readonly_uri(path), uri=True, timeout=5)
        except (OSError, sqlite3.Error):
            return None
        try:
            tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_master WHERE type='table'")}
            if "medias" in tables:
                columns = {row[1] for row in conn.execute("PRAGMA table_info(medias)")}
                if {"filename", "downloaded"} <= columns:
                    return cls.MEDIAS
            if {"campaign", "post_tier"} <= tables:
                return cls.CAMPAIGN
            return None
        except sqlite3.Error:
            return None
        finally:
            conn.close()

    def _databases(self, folder: str) -> list[str]:
        """Database files in a folder and in its direct subfolders.

        Args:
            folder: Folder to look at.

        Returns:
            Paths, sorted.
        """
        found = []
        with contextlib.suppress(OSError):
            for entry in sorted(os.scandir(folder), key=lambda e: e.name):
                if entry.is_file(follow_symlinks=False) and entry.name.lower().endswith(self.SUFFIXES):
                    found.append(entry.path)
                elif entry.is_dir(follow_symlinks=False):
                    with contextlib.suppress(OSError):
                        found += sorted(sub.path for sub in os.scandir(entry.path)
                                        if sub.is_file(follow_symlinks=False)
                                        and sub.name.lower().endswith(self.SUFFIXES))
        return found

    def _own_kind(self, folder: str) -> str | None:
        """Downloader of the databases at one level, cached.

        Args:
            folder: Folder to look at.

        Returns:
            ``medias``, ``campaign`` or None.
        """
        if folder not in self._own:
            kinds = {self.classify(path) for path in self._databases(folder)} - {None}
            self._own[folder] = self.MEDIAS if self.MEDIAS in kinds else (kinds.pop() if kinds else None)
        return self._own[folder]

    def kind(self, folder: str) -> str:
        """Downloader that manages a folder.

        Args:
            folder: Folder inside :attr:`root`.

        Returns:
            ``medias``, ``campaign`` or ``plain``.
        """
        folder = os.path.abspath(folder)
        if folder in self._kind:
            return self._kind[folder]
        chain = []
        current = folder
        result = self.PLAIN
        while True:
            chain.append(current)
            if current in self._kind:
                result = self._kind[current]
                break
            own = self._own_kind(current)
            if own:
                result = own
                break
            parent = os.path.dirname(current)
            if current == self.root or parent == current or not current.startswith(self.root):
                break
            current = parent
        for item in chain:
            self._kind[item] = result
        return result
