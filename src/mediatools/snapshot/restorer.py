"""Copy files from a state on the backup disk back to the computer."""
from __future__ import annotations

import os
import shutil
import subprocess
from dataclasses import dataclass

from mediatools.core.prompt import Prompt
from mediatools.snapshot.listing import SnapshotListing
from mediatools.snapshot.settings import SnapshotSettings


@dataclass(frozen=True)
class RestoreRequest:
    """What ``snapshot restore`` is asked to do.

    Attributes:
        name: State to restore from (``base``, ``alpha.0``, ``stand0`` ...).
        part: Path inside the source, relative; empty for all of it.
        target: Folder that takes the source's content instead of the
            source itself, or an empty text.
        update: Keep files that are newer in the target (``rsync -u``).
        delete: Remove what the state does not contain (asked first).
        dry_run: Only show what would happen.
    """

    name: str
    part: str = ""
    target: str = ""
    update: bool = False
    delete: bool = False
    dry_run: bool = False


class SnapshotRestorer:
    """Runs ``rsync -aH`` from a state to the source or another folder.

    Hard links are kept. The state on the disk is only read. With
    ``delete`` the user is asked before anything is removed (``-y``
    answers yes, the GUI asks in a dialog first); the exclude patterns
    protect excluded files of the target (caches) when the whole source
    is restored.

    Attributes:
        settings: Validated settings.
        log: Logger.
        prompt: Confirmation helper.
        listing: The states on the disk.
        rsync: rsync executable.
    """

    def __init__(self, settings: SnapshotSettings, logger, prompt: Prompt,
                 listing: SnapshotListing | None = None, rsync: str | None = None):
        """Wire the collaborators.

        Args:
            settings: Validated settings.
            logger: :class:`logging.Logger`.
            prompt: Confirmation helper.
            listing: States on the disk; built from settings if None.
            rsync: rsync executable; looked up on the PATH if None.
        """
        self.settings = settings
        self.log = logger
        self.prompt = prompt
        self.listing = listing or SnapshotListing(settings)
        self.rsync = rsync or shutil.which("rsync") or "rsync"

    @staticmethod
    def clean_part(part: str) -> str | None:
        """Check a path inside the source.

        Args:
            part: Path given by the user.

        Returns:
            The path without surrounding slashes, or None if it is absolute
            or climbs out with ``..``.
        """
        if os.path.isabs(part) or ".." in part.split("/"):
            return None
        return part.strip("/")

    def command(self, request: RestoreRequest, origin: str, destination: str) -> list[str]:
        """Build the rsync command line.

        Args:
            request: What to do.
            origin: File or folder in the state.
            destination: Where it goes.

        Returns:
            Argument list.
        """
        cmd = [self.rsync, "-aH", "--mkpath", "--info=progress2,stats1", "--no-inc-recursive"]
        if request.dry_run:
            cmd += ["--dry-run", "--itemize-changes"]
        if request.update:
            cmd.append("-u")
        if request.delete:
            cmd.append("--delete")
            if not request.part:
                cmd += [f"--exclude={pattern}" for pattern in self.settings.exclude]
        if os.path.isdir(origin):
            return cmd + [origin.rstrip("/") + "/", destination.rstrip("/") + "/"]
        return cmd + [origin, os.path.dirname(destination) + "/"]

    def restore(self, request: RestoreRequest) -> int:
        """Copy a state or part of it back.

        Args:
            request: What to do.

        Returns:
            0 on success, 1 if refused or rsync failed.
        """
        part = self.clean_part(request.part)
        if part is None:
            self.log.error("the path must be relative to %s and must not contain '..': %s",
                           self.settings.source, request.part)
            return 1
        entry = self.listing.find(request.name)
        if entry is None:
            names = ", ".join(e.name for e in self.listing.entries()) or "none (disk attached?)"
            self.log.error("no state %r on the disk; available: %s", request.name, names)
            return 1
        origin = os.path.join(entry.path, part) if part else entry.path
        if not os.path.lexists(origin):
            self.log.error("%s is not in %s", part, request.name)
            return 1
        base = os.path.abspath(os.path.expanduser(request.target)) if request.target \
            else self.settings.source
        destination = os.path.join(base, part) if part else base
        self.log.info("restore from %s (%s): %s\n  to: %s%s", entry.name,
                      entry.when.strftime("%Y-%m-%d %H:%M"), origin, destination,
                      " (dry run, nothing is changed)" if request.dry_run else "")
        if request.delete and not request.dry_run and not self.prompt.yes_no(
                f"Remove everything in {destination} that {entry.name} does not contain?"):
            self.log.error("restore cancelled")
            return 1
        code = subprocess.run(self.command(request, origin, destination), check=False).returncode
        if code not in (0, 24):
            self.log.error("rsync failed with exit code %i", code)
            return 1
        self.log.info("restore %s", "simulated" if request.dry_run else "complete")
        return 0
