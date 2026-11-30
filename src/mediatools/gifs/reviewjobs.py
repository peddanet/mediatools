"""The shrink jobs and the results of each that wait for review (read only)."""
from __future__ import annotations

import os
from collections.abc import Callable
from dataclasses import dataclass, field

from mediatools.core.datadir import DataDir
from mediatools.gifs.reviewlist import ReviewFolder, ReviewList
from mediatools.shrink.jobregistry import JobEntry, JobRegistry


@dataclass
class JobResults:
    """What one job left for review.

    Attributes:
        entry: The remembered job.
        folders: Folders with waiting GIFs (empty if none or not looked at).
        left_alone: Converted GIFs in folders that ``--accept`` leaves alone.
        note: Why the job cannot be reviewed (``video job``, ``folder missing``), or empty.
        unreadable: Folders whose database could not be read (since 1.28.2).
    """

    entry: JobEntry
    folders: list[ReviewFolder] = field(default_factory=list)
    left_alone: int = 0
    note: str = ""
    unreadable: list[str] = field(default_factory=list)

    @property
    def gif(self) -> bool:
        """True for a job of ``shrink --media gif``."""
        return self.entry.settings.get("media") == "gif"

    @property
    def waiting(self) -> int:
        """Number of waiting GIFs."""
        return sum(len(folder.waiting) for folder in self.folders)

    @property
    def reviewable(self) -> bool:
        """True if the job has results to review (waiting or incompletely rejected GIFs)."""
        return not self.note and any(folder.files for folder in self.folders)


class ReviewJobs:
    """Reads every remembered shrink job and the GIFs each one left for accept.

    A job is its root folder and its filters (:class:`JobSpec`); its
    results are the GIFs with status ``converted`` in that set, read from
    the folder databases (:class:`ReviewList`). Jobs whose sets overlap (a
    folder and a subfolder of it) show the same GIF in both: it was
    converted once and belongs to both sets. Video jobs are listed but have
    nothing to review (their results replace the originals at once).

    Attributes:
        db_name: File name of the shrink databases.
        registry: Creates the job registry (replaceable in tests).
    """

    def __init__(self, db_name: str, registry: Callable[[], JobRegistry] | None = None):
        """Bind to the shrink databases and the job registry.

        Args:
            db_name: File name of the shrink databases.
            registry: Creates the registry; ``<state>/jobs.json`` if None.
        """
        self.db_name = db_name
        self.registry = registry or self.default_registry

    @staticmethod
    def default_registry() -> JobRegistry:
        """Return the registry of the remembered shrink jobs.

        Returns:
            ``<state>/jobs.json`` (without ledger figures: not needed here).
        """
        datadir = DataDir()
        return JobRegistry(os.path.join(datadir.sub("state"), "jobs.json"), None, datadir.sub("logs"))

    def jobs(self) -> list[JobResults]:
        """List the jobs, the most recently active first, nothing read yet.

        Returns:
            One entry per job; video jobs and jobs whose root is gone have a note.
        """
        result = []
        for entry in self.registry().entries():
            item = JobResults(entry)
            if not item.gif:
                item.note = "video job"
            elif not os.path.isdir(entry.spec.root):
                item.note = "folder missing"
            result.append(item)
        return result

    def load(self, item: JobResults, heartbeat: Callable[[int], None] | None = None) -> JobResults:
        """Read the waiting GIFs of one job.

        Args:
            item: The job; filled in place.
            heartbeat: Called with the number of folders looked at so far, or None.

        Returns:
            The same item.
        """
        if item.note:
            return item
        listing = ReviewList(item.entry.spec.root, self.db_name, item.entry.spec.min_size)
        item.folders = listing.load(heartbeat)
        item.left_alone = listing.left_alone
        item.unreadable = listing.unreadable
        return item

    @staticmethod
    def report(items: list[JobResults], path: str) -> int:
        """Write the folders whose database could not be read, one per line.

        Args:
            items: Loaded jobs.
            path: Report file (created with mode 600; nothing is written
                when every database was read).

        Returns:
            Number of such folders (each once).
        """
        folders = sorted({folder for item in items for folder in item.unreadable})
        if folders:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
            with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
                handle.write("".join(folder + "\n" for folder in folders))
        return len(folders)

    @staticmethod
    def total(items: list[JobResults]) -> int:
        """Count the waiting GIFs of all jobs, each GIF once.

        Args:
            items: Loaded jobs.

        Returns:
            Number of distinct waiting GIFs.
        """
        return len({file.gif for item in items for folder in item.folders for file in folder.waiting})
