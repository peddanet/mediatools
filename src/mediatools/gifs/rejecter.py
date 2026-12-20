"""Reject converted GIFs in the review: the video goes, the GIF stays."""
from __future__ import annotations

import logging
import os
import stat
import time

from mediatools.core.prompt import Prompt
from mediatools.gifs.command import GifCommand, Item
from mediatools.gifs.converter import GifConverter
from mediatools.gifs.origin import OriginFinder
from mediatools.gifs.records import GifRecords


class GifRejecter:
    """Deletes the video of a converted GIF and marks the GIF ``rejected``.

    The GIF stays as it is. Every name of its data (hard links, found in
    the whole collection) is handled together: each ``.mp4`` name of the
    video is deleted and each name's row becomes ``rejected``, so neither
    ``--accept`` removes the GIF through another name nor a later ``shrink
    --media gif`` converts it again while it is unchanged.

    A video is deleted only if it is a regular file with the recorded size;
    anything else is left and reported, and the GIF stays ``converted``.

    Attributes:
        command: Scans the GIFs and reaches the folder records.
        log: Logger.
    """

    REASON = "rejected in the review"
    HEARTBEAT = 5.0
    """Seconds between progress lines of :meth:`reject_still`."""

    def __init__(self, command: GifCommand, log: logging.Logger):
        """Store the helpers.

        Args:
            command: GIF command (scan, records, configuration).
            log: Logger.
        """
        self.command = command
        self.log = log

    def items(self, root: str, paths: list[str]) -> tuple[list[Item], list[str]]:
        """Find the scan items of the given GIFs.

        Args:
            root: Tree to scan (the collection).
            paths: GIF paths named by the user.

        Returns:
            The items to reject - decided ``converted``, or decided
            ``rejected`` with a name still ``converted`` (a reject that
            missed names outside its search tree, finished now; since
            1.28.4) - and the paths that are not such a GIF.
        """
        wanted = {os.path.abspath(path) for path in paths}
        found: list[Item] = []
        seen: set[str] = set()
        for item in self.command.scan(root, 0, self.log):
            names = {name["path"] for name in item["names"]}
            hits = names & wanted
            status = (item["row"] or {}).get("status")
            unfinished = status == "rejected" and any((n["row"] or {}).get("status") == "converted"
                                                      for n in item["names"])
            if hits and (status == "converted" or unfinished):
                found.append(item)
                seen |= hits
        return found, sorted(wanted - seen)

    @staticmethod
    def outside(root: str, paths: list[str]) -> list[str]:
        """Return the GIFs that lie outside the searched tree.

        Args:
            root: Searched tree.
            paths: GIFs named by the user.

        Returns:
            Paths not below ``root``.
        """
        base = os.path.abspath(root)
        return [path for path in paths if os.path.commonpath([base, os.path.abspath(path)]) != base]

    def video_ok(self, path: str, size: int | None) -> bool:
        """Tell whether a ``.mp4`` name may be deleted.

        Args:
            path: The ``.mp4`` name.
            size: Recorded video size.

        Returns:
            True for a regular file of the recorded size (or a missing one).
        """
        try:
            info = os.lstat(path)
        except FileNotFoundError:
            return True
        if stat.S_ISREG(info.st_mode) and info.st_size == size:
            return True
        self.log.warning("left alone (not the recorded video): %s", path)
        return False

    def everything(self, root: str, job: str, min_size: int) -> list[Item]:
        """List every GIF of a job that a reject would take.

        Args:
            root: Tree to scan (the collection, or the job folder above it).
            job: Job folder: GIFs with a name below it count.
            min_size: Smallest GIF size of the job in bytes.

        Returns:
            The scan items with a name below the job folder that are
            ``converted`` or rejected in part; GIFs in folders of a
            downloader with a ``medias`` table are left out, as in the review.
        """
        base = os.path.abspath(job)
        result = []
        for item in self.command.scan(root, min_size, self.log):
            if item["kind"] == OriginFinder.MEDIAS:
                continue
            inside = [n["path"] for n in item["names"] if os.path.commonpath([base, n["path"]]) == base]
            status = (item["row"] or {}).get("status")
            unfinished = status == "rejected" and any((n["row"] or {}).get("status") == "converted"
                                                      for n in item["names"])
            if inside and (status == "converted" or unfinished):
                result.append(item)
        return result

    def reject_all(self, root: str, job: str, min_size: int, prompt: Prompt) -> int:
        """Reject every converted GIF of a job (``--reject-all``, since 1.28.5).

        Args:
            root: Tree searched for every name of the GIFs' data.
            job: Job folder.
            min_size: Smallest GIF size of the job in bytes.
            prompt: Asks before anything is deleted.

        Returns:
            Exit code of :meth:`reject`.
        """
        return self.apply(self.everything(root, job, min_size), [], prompt)

    def reject_still(self, root: str, job: str, min_size: int, prompt: Prompt) -> int:
        """Take back the conversions of still images (``--reject-still``, since 1.31.0).

        Every converted GIF of the job that is waiting for accept is decoded
        once (:meth:`GifConverter.still`); for each single image the video
        is deleted and the GIF stays, with status ``still``. Accepted GIFs
        are gone and cannot be checked.

        Args:
            root: Tree searched for every name of the GIFs' data.
            job: Job folder.
            min_size: Smallest GIF size of the job in bytes.
            prompt: Asks before anything is deleted.

        Returns:
            Exit code of :meth:`apply`.
        """
        candidates = self.everything(root, job, min_size)
        self.log.info("checking %i converted GIF(s) for single images - each is decoded once", len(candidates))
        stills, last = [], time.monotonic()
        for number, item in enumerate(candidates, 1):
            if self.command.converter.still(item["path"]):
                stills.append(item)
            if time.monotonic() - last >= self.HEARTBEAT or number == len(candidates):
                last = time.monotonic()
                self.log.info("  %i of %i checked, %i single image(s)", number, len(candidates), len(stills))
        if not stills:
            self.log.info("no single image among the converted GIFs - nothing to change")
            return 0
        return self.apply(stills, [], prompt, "still", GifConverter.STILL)

    def reject(self, root: str, paths: list[str], prompt: Prompt) -> int:
        """Reject GIFs: delete their videos, mark them ``rejected``.

        Args:
            root: Collection folder (searched for every name of the GIFs' data).
            paths: GIFs to reject.
            prompt: Asks before anything is deleted.

        Returns:
            0 done or declined, 1 if a path was not a converted GIF or a
            video could not be deleted, 2 if a path lies outside ``root``
            (nothing is changed then; since 1.28.4).
        """
        stray = self.outside(root, paths)
        if stray:
            for path in stray:
                self.log.error("outside the searched tree %s - give the job folder as PATH: %s", root, path)
            return 2
        items, unknown = self.items(root, paths)
        return self.apply(items, unknown, prompt)

    def apply(self, items: list[Item], unknown: list[str], prompt: Prompt,  # pylint: disable=too-many-locals
              status: str = "rejected", reason: str | None = None) -> int:
        """Show the plan, ask, then reject the GIFs.

        Args:
            items: Scan items to reject.
            unknown: Named paths that are no such GIF (reported, counted as not changed).
            prompt: Asks before anything is deleted.
            status: Status the GIFs get (``still`` for :meth:`reject_still`, since 1.31.0).
            reason: Reason recorded with it; None for :attr:`REASON`.

        Returns:
            0 done or declined, 1 if a path was not a converted GIF or a
            video could not be deleted.
        """
        for path in unknown:
            self.log.error("not a converted GIF waiting for --accept: %s", path)
        if not items:
            self.log.info("nothing to reject")
            return 1 if unknown else 0
        videos = sum(len(item["names"]) for item in items)
        self.log.info("plan: %i GIF file(s) keep their GIF; %i video name(s) are deleted, %.1f MB",
                      len(items), videos, sum((i["row"] or {}).get("video_size") or 0 for i in items) / 1e6)
        if not prompt.yes_no(f"Reject {len(items)} GIF(s) and delete their videos?"):
            self.log.info("nothing was changed")
            return 0
        failed = len(unknown)
        for item in items:
            row = item["row"] or {}
            targets = [GifRecords.video_of(name["path"], name["row"]) for name in item["names"]]
            if not all(self.video_ok(target, row.get("video_size")) for target in targets):
                failed += 1
                continue
            try:
                for target in targets:
                    if os.path.lexists(target):
                        os.remove(target)
            except OSError as error:
                self.log.error("cannot delete %s: %s", target, error)
                failed += 1
                continue
            for name in item["names"]:
                folder, base = os.path.split(name["path"])
                self.command.records(folder).set_status(base, status, reason or self.REASON)
            self.log.info("%s: %s", status, item["path"])
        self.log.info("done: %i %s, %i not changed", len(items) + len(unknown) - failed, status, failed)
        return 1 if failed else 0
