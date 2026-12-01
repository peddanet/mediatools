"""The states of the source on the backup disk, newest first."""
from __future__ import annotations

import os
import re
from datetime import datetime

from mediatools.snapshot.entry import SnapshotEntry
from mediatools.snapshot.settings import SnapshotSettings


class SnapshotListing:
    """Finds the base, the snapshots and an unfinished sync.

    Read-only; used by ``snapshot status``, ``snapshot list``,
    ``snapshot restore`` and the snapshot window of the GUI.

    Attributes:
        settings: Validated settings.
    """

    NAME = re.compile(r"^(?:[a-z]+\.\d+|stand0|\.sync)$")
    """Folder names in the snapshot root that are states of the source."""

    def __init__(self, settings: SnapshotSettings):
        """Remember the settings.

        Args:
            settings: Validated settings.
        """
        self.settings = settings

    @staticmethod
    def _when(path: str) -> datetime:
        """Return the modification time of a folder.

        Args:
            path: Folder.

        Returns:
            Local time.
        """
        return datetime.fromtimestamp(os.stat(path).st_mtime)

    def entries(self) -> list[SnapshotEntry]:
        """List every state whose folder exists, newest first, the base last.

        Returns:
            The entries; empty if the disk is not attached.
        """
        found: list[SnapshotEntry] = []
        root = self.settings.root
        if os.path.isdir(root):
            for item in os.scandir(root):
                if not (item.is_dir(follow_symlinks=False) and self.NAME.match(item.name)):
                    continue
                mirror = self.settings.mirror(item.path)
                if os.path.isdir(mirror):
                    kind = "sync" if item.name == ".sync" else "snapshot"
                    found.append(SnapshotEntry(item.name, kind, self._when(item.path), mirror))
        found.sort(key=lambda entry: entry.when, reverse=True)
        base = self.settings.base
        if base and os.path.isdir(base):
            found.append(SnapshotEntry("base", "base", self._when(base), base))
        return found

    def find(self, name: str) -> SnapshotEntry | None:
        """Return the entry of a name.

        Args:
            name: ``base``, ``alpha.0``, ``stand0`` ...

        Returns:
            The entry, or None if there is no such state.
        """
        for entry in self.entries():
            if entry.name == name:
                return entry
        return None
