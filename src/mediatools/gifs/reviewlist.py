"""The converted GIFs that wait for ``--accept``, per folder (read only)."""
from __future__ import annotations

import os
import sqlite3
import stat
import time
from collections import Counter
from collections.abc import Callable
from dataclasses import dataclass, field

from mediatools.core.walker import TreeWalker
from mediatools.gifs.origin import OriginFinder
from mediatools.gifs.records import GifRecords


@dataclass
class ReviewFile:
    """One converted GIF and its video.

    Attributes:
        gif: Path of the GIF.
        video: Path of its video ``x.mp4``.
        size: GIF size in bytes.
        video_size: Video size in bytes.
        key: Device and inode of the GIF's data.
        rejected: True if another name of the same data is ``rejected``:
            accept leaves it alone, and *Reject* finishes the reject of the
            names still ``converted`` (since 1.28.4).
    """

    gif: str
    video: str
    size: int
    video_size: int
    key: tuple[int, int] = (0, 0)
    rejected: bool = False


@dataclass
class ReviewFolder:
    """The waiting GIFs of one folder.

    Attributes:
        path: The folder.
        action: What ``--accept`` does there: ``delete`` the GIF, or
            ``link`` (folders of a downloader with ``campaign`` tables).
        files: The waiting GIFs, by name.
    """

    path: str
    action: str
    files: list[ReviewFile] = field(default_factory=list)

    @property
    def waiting(self) -> list[ReviewFile]:
        """The GIFs that wait for accept (not those rejected in part)."""
        return [item for item in self.files if not item.rejected]

    @property
    def size(self) -> int:
        """Sum of the sizes of the waiting GIFs in bytes."""
        return sum(item.size for item in self.waiting)

    @property
    def video_size(self) -> int:
        """Sum of the video sizes of the waiting GIFs in bytes."""
        return sum(item.video_size for item in self.waiting)


class ReviewList:
    """Collects the GIFs with status ``converted`` from the folder databases.

    Only the databases are read and the files looked at; nothing is
    changed. A GIF counts as waiting only if accept would take it: if any
    name of its data is ``rejected``, it is listed as rejected instead (the
    same decision as :meth:`GifCommand.settle`, since 1.28.4). A GIF
    counts once even with several names (hard links), like in
    ``--accept``; a GIF whose file or video is gone is left out
    (``--accept`` would skip it as well). GIFs in folders of a downloader with a ``medias``
    table are left alone by ``--accept`` and only counted
    (:attr:`left_alone`).

    Since 1.28.1 the list belongs to a shrink job: its root and its
    smallest GIF size (``--min-size``) select the GIFs, the same set the
    job converted and its ``--accept`` removes.

    Attributes:
        root: Root folder of the job.
        db_name: File name of the shrink databases.
        min_size: Smallest GIF size of the job in bytes (0: all).
        left_alone: Converted GIFs in folders that ``--accept`` leaves alone.
        unreadable: Folders whose database could not be read (since
            1.28.2: listed and reported instead of ending the whole load).
        counts: Rows of the job's set by status (``converted``,
            ``committed``, ``rejected``, ``taken`` ...; each file name
            counts; since 1.28.5) - what the job did so far.
        HEARTBEAT: Seconds between two calls of the heartbeat.
    """

    HEARTBEAT = 2.0

    def __init__(self, root: str, db_name: str, min_size: int = 0):
        """Bind the list to the set of a job.

        Args:
            root: Root folder of the job.
            db_name: File name of the shrink databases.
            min_size: Smallest GIF size of the job in bytes (0: all).
        """
        self.root = os.path.abspath(root)
        self.db_name = db_name
        self.min_size = min_size
        self.left_alone = 0
        self.unreadable: list[str] = []
        self.counts: Counter = Counter()

    def load(self, heartbeat: Callable[[int], None] | None = None) -> list[ReviewFolder]:
        """Walk the collection and read every folder database.

        Args:
            heartbeat: Called every :attr:`HEARTBEAT` seconds with the number
                of folders looked at so far, or None.

        Returns:
            Folders with at least one waiting GIF, sorted by path.
        """
        origins = OriginFinder(self.root)
        seen: set[tuple[int, int]] = set()
        rejected: set[tuple[int, int]] = set()
        result: list[ReviewFolder] = []
        self.left_alone = 0
        self.unreadable = []
        self.counts = Counter()
        last, looked = time.monotonic(), 0
        for folder, _dirs, names in TreeWalker().walk(self.root):
            looked += 1
            if heartbeat is not None and time.monotonic() - last >= self.HEARTBEAT:
                heartbeat(looked)
                last = time.monotonic()
            if self.db_name not in names:
                continue
            try:
                every = list(GifRecords(folder, self.db_name).all().values())
            except sqlite3.Error:
                self.unreadable.append(folder)
                continue
            self.counts.update(row["status"] for row in every if (row["size"] or 0) >= self.min_size)
            rejected |= self.keys(folder, [row for row in every if row["status"] == "rejected"])
            rows = [row for row in every if row["status"] == "converted" and (row["size"] or 0) >= self.min_size]
            if not rows:
                continue
            kind = origins.kind(folder)
            if kind == OriginFinder.MEDIAS:
                self.left_alone += len(rows)
                continue
            entry = ReviewFolder(folder, "link" if kind == OriginFinder.CAMPAIGN else "delete")
            for row in sorted(rows, key=lambda r: r["name"]):
                found = self.waiting(folder, row, seen)
                if found is not None:
                    entry.files.append(found)
            if entry.files:
                result.append(entry)
        for entry in result:
            for item in entry.files:
                item.rejected = item.key in rejected
        return result

    @staticmethod
    def keys(folder: str, rows: list[dict]) -> set[tuple[int, int]]:
        """Return device and inode of the GIFs of some rows.

        Args:
            folder: Their folder.
            rows: Rows.

        Returns:
            Keys of the GIFs that still exist.
        """
        result = set()
        for row in rows:
            try:
                info = os.lstat(os.path.join(folder, row["name"]))
            except OSError:
                continue
            result.add((info.st_dev, info.st_ino))
        return result

    @staticmethod
    def waiting(folder: str, row: dict, seen: set[tuple[int, int]]) -> ReviewFile | None:
        """Check one ``converted`` row against the files.

        Args:
            folder: Its folder.
            row: The row.
            seen: Data already counted (device, inode); extended here.

        Returns:
            The waiting GIF, or None if a file is gone or the data was counted.
        """
        gif = os.path.join(folder, row["name"])
        video = os.path.join(folder, row["video"] or GifRecords.video_name(row["name"]))
        try:
            info = os.lstat(gif)
            video_info = os.stat(video)
        except OSError:
            return None
        key = (info.st_dev, info.st_ino)
        if not stat.S_ISREG(info.st_mode) or key in seen:
            return None
        seen.add(key)
        return ReviewFile(gif, video, info.st_size, video_info.st_size, key)
