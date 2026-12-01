"""Remove converted GIFs: delete them or leave a link for a downloader."""
from __future__ import annotations

import contextlib
import json
import logging
import os
import stat
import time
from collections.abc import Callable
from typing import TypedDict

from mediatools.gifs.commitprogress import CommitProgress
from mediatools.gifs.origin import OriginFinder


class StepName(TypedDict):
    """One name of the GIF file to remove.

    Keys:
        gif: Path of the name.
        video: Its ``.mp4`` name (a hard link of the one video).
        kind: Downloader of its folder (``campaign`` gets a link).
    """

    gif: str
    video: str
    kind: str


class Step(TypedDict):
    """One GIF file to remove, with every name the scan found.

    Keys:
        names: The names below the root (``_flat`` excluded); the first is
            the one the video was encoded from.
        size: GIF size in bytes (as recorded).
        sha256: GIF digest (as recorded).
        others: Further names of the GIF's data the scan did not see (hard
            links, e.g. in ``_flat``).
    """

    names: list[StepName]
    size: int
    sha256: str
    others: list[str]


class GifCommitter:
    """Second stage of ``mediatools gif``: the GIFs go.

    Before anything is removed each GIF is checked again: it must still be
    the file that was converted (same size and SHA-256) and its video must
    exist. Further names of the same data (hard links, e.g. made by
    ``flatten``) are replaced by a hard link to the video with ``.mp4``
    instead of their extension; otherwise removing the GIF would free
    nothing. If that ``.mp4`` name belongs to another file, the further name
    gets the free name ``<name>.mp4`` (e.g. ``x.webp.mp4``), then
    ``<name>~2.mp4`` and so on (:meth:`video_target`, since 1.28.5; before,
    the GIF was kept).

    In folders of a downloader with ``campaign`` tables the GIF becomes a symbolic link
    ``x.gif -> x.mp4``: a downloader that looks for ``x.gif`` finds a file
    and does not fetch it again. Elsewhere the GIF is deleted.

    Attributes:
        log: Logger.
    """

    def __init__(self, log: logging.Logger):
        """Store the logger.

        Args:
            log: Logger.
        """
        self.log = log

    @staticmethod
    def other_names(root: str, steps: list[Step], log: logging.Logger | None = None) -> None:
        """Find the further names of GIFs whose data has several names.

        Walks the whole tree, ``_flat`` folders included (hidden folders
        are left out), and fills ``others`` of the affected steps.

        Args:
            root: Tree to search.
            steps: Steps; changed in place.
            log: Logs a heartbeat every :attr:`CommitProgress.INTERVAL`
                seconds while the tree is searched (since 1.28.3), or None.
        """
        wanted: dict[tuple[int, int], Step] = {}
        for step in steps:
            info = os.stat(step["names"][0]["gif"])
            if info.st_nlink > len(step["names"]):
                wanted[(info.st_dev, info.st_ino)] = step
        if not wanted:
            return
        last, looked = time.monotonic(), 0
        for folder, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            looked += 1
            if log is not None and time.monotonic() - last >= CommitProgress.INTERVAL:
                log.info("  ... looking for further names of the GIFs: %i folder(s) so far", looked)
                last = time.monotonic()
            for name in files:
                path = os.path.join(folder, name)
                with contextlib.suppress(OSError):
                    info = os.lstat(path)
                    found = wanted.get((info.st_dev, info.st_ino))
                    if found is not None and path not in {n["gif"] for n in found["names"]}:
                        found["others"].append(path)

    @staticmethod
    def write(path: str, steps: list[Step]) -> None:
        """Store the steps as a JSON record (mode 600).

        Args:
            path: Target file.
            steps: Steps.
        """
        with open(path, "w", encoding="utf-8", errors="surrogateescape") as handle:
            json.dump({"kind": "gif-commit", "steps": steps}, handle, indent=1)
        os.chmod(path, 0o600)

    @staticmethod
    def video_target(other: str, video: tuple[int, int]) -> tuple[str, bool]:
        """Choose the ``.mp4`` name a further name of a GIF's data becomes.

        Args:
            other: The further name.
            video: Device and inode of the video.

        Returns:
            The name and whether it differs from the plain ``x.mp4``: ``x.mp4``
            if it is free or already the video, else the first free (or
            video) name of ``x.webp.mp4``, ``x.webp~2.mp4``, ``x.webp~3.mp4`` ...

        Raises:
            FileExistsError: None of the 1000 names is free.
        """
        plain = os.path.splitext(other)[0] + ".mp4"
        candidates = [plain, other + ".mp4"] + [f"{other}~{number}.mp4" for number in range(2, 1000)]
        for candidate in candidates:
            try:
                info = os.lstat(candidate)
            except FileNotFoundError:
                return candidate, candidate != plain
            if (info.st_dev, info.st_ino) == video:
                return candidate, candidate != plain
        raise FileExistsError(f"no free .mp4 name for {other}")

    def _relink(self, step: Step) -> list[tuple[str, str]]:
        """Replace the further names of a GIF's data by names of the video.

        Args:
            step: Step with ``others``.

        Returns:
            The further names that got another name than ``x.mp4``, with that name.

        Raises:
            OSError: A name could not be linked or removed (the GIF stays;
                names replaced before stay replaced - they point at the
                checked video).
        """
        video = os.stat(step["names"][0]["video"])
        renamed = []
        for other in step["others"]:
            target, moved = self.video_target(other, (video.st_dev, video.st_ino))
            if not os.path.lexists(target):
                os.link(step["names"][0]["video"], target)
            os.remove(other)
            if moved:
                renamed.append((other, target))
                self.log.info("further name replaced under another name (its .mp4 name belongs to another "
                              "file): %s -> %s", other, os.path.basename(target))
        return renamed

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    def apply(self, steps: list[Step], digest: Callable[[str], str],
              done: Callable[[Step], None], progress: CommitProgress | None = None,
              missed: Callable[[str, str], None] | None = None) -> dict[str, int]:
        """Remove the GIFs of the steps that still match.

        Args:
            steps: Steps.
            digest: Function path -> SHA-256 (the GIF is read once more).
            done: Called with every step whose GIF was removed.
            progress: Logs where the run stands (since 1.28.3), or None.
            missed: Called with the GIF and the reason for every GIF that
                stays (since 1.28.5), or None.

        Returns:
            Counts ``removed``, ``linked``, ``relinked`` (further names
            replaced), ``renamed`` (of them under another name than
            ``x.mp4``, since 1.28.5), ``skipped`` (see :meth:`check`),
            ``error`` and ``freed`` (bytes).
        """
        result = {"removed": 0, "linked": 0, "relinked": 0, "renamed": 0, "skipped": 0, "error": 0, "freed": 0}
        for step in steps:
            first = step["names"][0]["gif"]
            freed = result["freed"]
            if progress is not None:
                progress.begin(first)
            try:
                reason = self.check(step, digest)
                if reason:
                    result["skipped"] += 1
                    self.log.warning("not removed (%s): %s", reason, first)
                    if missed is not None:
                        missed(first, reason)
                    continue
                result["renamed"] += len(self._relink(step))
                result["relinked"] += len(step["others"])
                for name in step["names"]:
                    if name["kind"] == OriginFinder.CAMPAIGN:
                        tmp = os.path.join(os.path.dirname(name["gif"]), f".{os.path.basename(name['gif'])}.link")
                        with contextlib.suppress(FileNotFoundError):
                            os.remove(tmp)
                        os.symlink(os.path.basename(name["video"]), tmp)
                        os.replace(tmp, name["gif"])
                        result["linked"] += 1
                    else:
                        os.remove(name["gif"])
                        result["removed"] += 1
                result["freed"] += step["size"]
                done(step)
            except OSError as error:
                result["error"] += 1
                self.log.error("cannot remove %s: %s", first, error)
                if missed is not None:
                    missed(first, f"error: {error.strerror or error}")
            finally:
                if progress is not None:
                    progress.end(step["size"] or 0, result["freed"] - freed)
        return result

    @classmethod
    def unchanged(cls, step: Step, digest: Callable[[str], str]) -> bool:
        """Check that a GIF file is still the one that was converted.

        Args:
            step: Step.
            digest: Function path -> SHA-256.

        Returns:
            True if the step may run (:meth:`check` found nothing).
        """
        return not cls.check(step, digest)

    @staticmethod  # pylint: disable-next=too-many-return-statements
    def check(step: Step, digest: Callable[[str], str]) -> str:
        """Tell why a GIF file may not be removed, if it may not.

        Every name must still be a regular file of the same data, every
        ``.mp4`` name a name of the same video, and the data must have the
        recorded size and SHA-256.

        Args:
            step: Step.
            digest: Function path -> SHA-256.

        Returns:
            Empty if the step may run, else the reason (since 1.28.5; before,
            only "changed or video missing").
        """
        try:
            first = os.lstat(step["names"][0]["gif"])
        except FileNotFoundError:
            return "GIF gone"
        try:
            video = os.stat(step["names"][0]["video"])
        except FileNotFoundError:
            return "video missing"
        for name in step["names"]:
            try:
                info = os.lstat(name["gif"])
                other = os.stat(name["video"])
            except FileNotFoundError:
                return "a name of the GIF or its .mp4 name is gone"
            if not stat.S_ISREG(info.st_mode) or (info.st_dev, info.st_ino) != (first.st_dev, first.st_ino):
                return "a name of the GIF is no longer the same file"
            if (other.st_dev, other.st_ino) != (video.st_dev, video.st_ino):
                return "an .mp4 name is no longer the converted video"
        if first.st_size != step["size"]:
            return "GIF changed since conversion (size)"
        if digest(step["names"][0]["gif"]) != step["sha256"]:
            return "GIF changed since conversion (content)"
        return ""
