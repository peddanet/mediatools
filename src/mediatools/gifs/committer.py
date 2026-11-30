"""Remove converted GIFs: delete them or leave a link for a downloader."""
from __future__ import annotations

import contextlib
import json
import logging
import os
from collections.abc import Callable
from typing import TypedDict

from mediatools.gifs.origin import OriginFinder


class Step(TypedDict):
    """One GIF to remove.

    Keys:
        gif: Path of the GIF.
        video: Path of the video that replaces it.
        size: GIF size in bytes (as recorded).
        sha256: GIF digest (as recorded).
        kind: Downloader of the folder (``campaign`` gets a link).
        others: Further names of the GIF's data (hard links, e.g. in ``_flat``).
    """

    gif: str
    video: str
    size: int
    sha256: str
    kind: str
    others: list[str]


class GifCommitter:
    """Second stage of ``mediatools gif``: the GIFs go.

    Before anything is removed each GIF is checked again: it must still be
    the file that was converted (same size and SHA-256) and its video must
    exist. Further names of the same data (hard links, e.g. made by
    ``flatten``) get a hard link to the video with ``.mp4`` instead of
    ``.gif``; otherwise removing the GIF would free nothing.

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
    def other_names(root: str, steps: list[Step]) -> None:
        """Find the further names of GIFs whose data has several names.

        Walks the whole tree, ``_flat`` folders included (hidden folders
        are left out), and fills ``others`` of the affected steps.

        Args:
            root: Tree to search.
            steps: Steps; changed in place.
        """
        wanted: dict[tuple[int, int], Step] = {}
        for step in steps:
            info = os.stat(step["gif"])
            if info.st_nlink > 1:
                wanted[(info.st_dev, info.st_ino)] = step
        if not wanted:
            return
        for folder, dirs, files in os.walk(root):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            for name in files:
                path = os.path.join(folder, name)
                with contextlib.suppress(OSError):
                    info = os.lstat(path)
                    found = wanted.get((info.st_dev, info.st_ino))
                    if found is not None and path != found["gif"]:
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

    def _relink(self, step: Step) -> bool:
        """Point the further names of a GIF's data at the video.

        Args:
            step: Step with ``others``.

        Returns:
            True if every further name was replaced.
        """
        video = os.stat(step["video"])
        for other in step["others"]:
            target = os.path.splitext(other)[0] + ".mp4"
            if os.path.lexists(target):
                info = os.lstat(target)
                if (info.st_dev, info.st_ino) != (video.st_dev, video.st_ino):
                    self.log.warning("kept: a further name of a GIF cannot get its .mp4 name (taken): %s", other)
                    return False
            else:
                os.link(step["video"], target)
            os.remove(other)
        return True

    def apply(self, steps: list[Step], digest: Callable[[str], str],
              done: Callable[[Step], None]) -> dict[str, int]:
        """Remove the GIFs of the steps that still match.

        Args:
            steps: Steps.
            digest: Function path -> SHA-256 (the GIF is read once more).
            done: Called with every step whose GIF was removed.

        Returns:
            Counts ``removed``, ``linked``, ``skipped``, ``error`` and ``freed``
            (bytes).
        """
        result = {"removed": 0, "linked": 0, "skipped": 0, "error": 0, "freed": 0}
        for step in steps:
            try:
                if not os.path.isfile(step["video"]) or os.path.islink(step["gif"]) \
                        or os.path.getsize(step["gif"]) != step["size"] or digest(step["gif"]) != step["sha256"]:
                    result["skipped"] += 1
                    self.log.warning("skipped (changed since conversion or video missing): %s", step["gif"])
                    continue
                if not self._relink(step):
                    result["skipped"] += 1
                    continue
                if step["kind"] == OriginFinder.CAMPAIGN:
                    tmp = os.path.join(os.path.dirname(step["gif"]), f".{os.path.basename(step['gif'])}.link")
                    with contextlib.suppress(FileNotFoundError):
                        os.remove(tmp)
                    os.symlink(os.path.basename(step["video"]), tmp)
                    os.replace(tmp, step["gif"])
                    result["linked"] += 1
                else:
                    os.remove(step["gif"])
                    result["removed"] += 1
                result["freed"] += step["size"]
                done(step)
            except OSError as error:
                result["error"] += 1
                self.log.error("cannot remove %s: %s", step["gif"], error)
        return result
