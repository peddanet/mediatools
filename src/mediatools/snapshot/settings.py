"""Validated snapshot settings taken from the configuration file."""
from __future__ import annotations

import os
from dataclasses import dataclass

from mediatools.core.config import Config


@dataclass(frozen=True)
class SnapshotSettings:
    """All values needed by :class:`Snapshotter`, already checked.

    Attributes:
        source: Absolute directory that is backed up.
        disk: Mount point of the backup disk.
        root: Absolute snapshot root on the disk.
        retain: ``(level, count)`` from the most to the least frequent level.
        exclude: rsync exclude patterns.
        max_deletions: Abort threshold for files removed from the mirror.
        base: Permanent base on the disk (an unchanged copy of the source
            that every run links unchanged files to), or an empty text.
    """

    source: str
    disk: str
    root: str
    retain: tuple[tuple[str, int], ...]
    exclude: tuple[str, ...]
    max_deletions: int
    base: str = ""

    LEVELS = ("alpha", "beta", "gamma", "delta")
    PERIOD_DAYS = {"beta": 7, "gamma": 30, "delta": 365}

    @classmethod
    def from_config(cls, config: Config) -> "SnapshotSettings":
        """Read and validate the ``[snapshot]`` section.

        Args:
            config: Loaded configuration.

        Returns:
            The settings.

        Raises:
            SystemExit: With an explanation of the expected value if
                something is missing or inconsistent.
        """
        source = config.path_value("snapshot", "source")
        disk = config.path_value("snapshot", "disk")
        if not source or not disk:
            missing = [key for key, value in (("source", source), ("disk", disk)) if not value]
            raise SystemExit(
                "Error: [snapshot] " + ", ".join(missing) + f" not set in {config.path}\n"
                "  source = directory to back up, e.g. ~/Pictures/collection\n"
                "  disk   = mount point of the backup disk, e.g. /media/USER/BACKUP\n"
                "Show mount points with: lsblk -o NAME,SIZE,FSTYPE,LABEL,MOUNTPOINTS")
        relative = config.get("snapshot", "root") or "rsnapshot"
        if os.path.isabs(relative) or ".." in relative.split("/"):
            raise SystemExit("Error: [snapshot] root must be a directory name relative "
                             f"to the disk, found {relative!r}")
        retain = []
        for level in cls.LEVELS:
            count = config.integer("snapshot", f"retain_{level}")
            if count < 0:
                raise SystemExit(f"Error: [snapshot] retain_{level} must be >= 0")
            if count:
                retain.append((level, count))
        if not retain or retain[0][0] != "alpha":
            raise SystemExit("Error: [snapshot] retain_alpha must be at least 1")
        exclude = tuple(p.strip() for p in config.get("snapshot", "exclude").split(",")
                        if p.strip())
        root = os.path.join(disk, relative)
        base = config.path_value("snapshot", "base") or ""
        # the root may lie inside the base (one encrypted folder holds both), not the reverse
        if base and (base == os.path.normpath(root) or base.startswith(os.path.normpath(root) + os.sep)):
            raise SystemExit("Error: [snapshot] base must not be the snapshot root or lie "
                             f"inside it, found {base!r}")
        return cls(source=source, disk=disk, root=root, retain=tuple(retain), exclude=exclude,
                   max_deletions=config.integer("snapshot", "max_deletions"), base=base)

    def mirror(self, base: str) -> str:
        """Return where the source lives inside a snapshot directory.

        rsnapshot is used with ``--relative`` and the backup destination
        ``localhost/``, so ``/home/u/coll`` ends up in
        ``<base>/localhost/home/u/coll``.

        Args:
            base: Snapshot directory, e.g. ``<root>/.sync`` or ``<root>/alpha.0``.

        Returns:
            Absolute path of the mirrored source inside ``base``.
        """
        return os.path.join(base, "localhost", self.source.lstrip(os.sep))

    def base_links(self) -> str:
        """Return the directory that rsync gets as additional ``--link-dest``.

        rsync looks for ``<dir>/<source path>/<file>`` because rsnapshot
        runs it with ``--relative``; the base itself holds ``<file>``
        directly. The directory therefore contains the source path as
        folders whose last one is a symbolic link to the base (see
        :meth:`base_anchor`).

        Returns:
            ``<root>/.base/localhost``.
        """
        return os.path.join(self.root, ".base", "localhost")

    def base_anchor(self) -> str:
        """Return the symbolic link that points to the base.

        Returns:
            ``<root>/.base/localhost/<source path>``.
        """
        return os.path.join(self.base_links(), self.source.lstrip(os.sep))
