"""Replace identical copies by hard links - with a plan and an undo."""
from __future__ import annotations

import json
import logging
import os
import shutil

from mediatools.dupes.finder import Entry


class DuplicateLinker:
    """Turns groups of identical files into one file with several names.

    For every group of exact duplicates one file is kept (the **keeper**:
    most hard links, then the oldest, then the shortest path); every name
    of every other file of the group becomes a hard link to the keeper.
    Space is freed for a replaced file only when all of its names lie in
    the searched tree - a file with a name elsewhere keeps its data there.

    Each replacement is checked first: the name must still be the planned
    file (device, inode, size, mtime) and the keeper must still have the
    planned size, both on the same file system. The new link is created
    under a temporary name in the same directory and renamed over the old
    name (atomic); nothing is deleted any other way. The replaced name takes
    over the keeper's time stamp and permissions (one file, one inode).

    :meth:`undo` gives every replaced file a copy of its own again, with
    its old time stamp and permissions, as long as the name is still a
    link to the keeper; names that shared one file before share the
    restored copy again. It needs the space of the copies.

    Attributes:
        log: Logger.
    """

    TMP = ".dupelink-"

    def __init__(self, log: logging.Logger):
        """Store the logger.

        Args:
            log: Logger.
        """
        self.log = log

    @staticmethod
    def keeper(group: list[Entry]) -> Entry:
        """Choose the file that stays.

        Args:
            group: Identical files.

        Returns:
            The file with most hard links, then the oldest, then the
            shortest path.
        """
        return min(group, key=lambda e: (-e["links"], e["stat"].st_mtime_ns, len(e["path"]), e["path"]))

    def plan(self, groups: list[list[Entry]]) -> tuple[list[dict], dict]:
        """Plan the replacements.

        Args:
            groups: Exact groups from :meth:`DuplicateFinder.exact`.

        Returns:
            Steps (one per name to replace) and counters ``groups``,
            ``names``, ``freed`` (bytes), ``other_fs`` (groups left out
            because their files lie on different file systems), ``outside``
            (replaced files that keep their data through a name outside
            the tree).
        """
        steps: list[dict] = []
        counts = {"groups": 0, "names": 0, "freed": 0, "other_fs": 0, "outside": 0}
        for group in groups:
            keep = self.keeper(group)
            if len({e["stat"].st_dev for e in group}) > 1:
                counts["other_fs"] += 1
                continue
            counts["groups"] += 1
            for entry in group:
                if entry is keep:
                    continue
                if entry["links"] == len(entry["names"]):
                    counts["freed"] += entry["size"]
                else:
                    counts["outside"] += 1
                st = entry["stat"]
                for name in entry["names"]:
                    steps.append({"target": name, "keeper": keep["path"], "size": entry["size"],
                                  "dev": st.st_dev, "ino": st.st_ino, "mtime_ns": st.st_mtime_ns,
                                  "mode": st.st_mode & 0o7777, "keeper_ino": keep["stat"].st_ino,
                                  "digest": entry.get("digest", "")})
                    counts["names"] += 1
        return steps, counts

    def apply(self, steps: list[dict]) -> dict:
        """Replace the planned names by hard links to their keeper.

        Args:
            steps: Steps from :meth:`plan`.

        Returns:
            Counters ``linked``, ``skipped`` (changed since planning),
            ``error``.
        """
        counts = {"linked": 0, "skipped": 0, "error": 0}
        for step in steps:
            try:
                target, keeper = os.stat(step["target"]), os.stat(step["keeper"])
            except OSError:
                counts["skipped"] += 1
                continue
            if ((target.st_dev, target.st_ino, target.st_size, target.st_mtime_ns)
                    != (step["dev"], step["ino"], step["size"], step["mtime_ns"])
                    or keeper.st_ino != step["keeper_ino"] or keeper.st_size != step["size"]
                    or keeper.st_dev != target.st_dev):
                self.log.warning("changed since planning, left alone: %s", step["target"])
                counts["skipped"] += 1
                continue
            tmp = self._tmp(step["target"])
            try:
                os.link(step["keeper"], tmp)
                os.replace(tmp, step["target"])
                counts["linked"] += 1
            except OSError as error:
                self._remove(tmp)
                self.log.error("cannot link %s: %s", step["target"], error)
                counts["error"] += 1
        return counts

    def undo(self, steps: list[dict]) -> dict:
        """Give every replaced name a copy of its own again.

        Args:
            steps: Steps of an applied plan.

        Returns:
            Counters ``restored``, ``skipped`` (no longer a link to the
            keeper), ``error``.
        """
        counts = {"restored": 0, "skipped": 0, "error": 0}
        restored: dict[tuple[int, int], str] = {}        # names of one former file share it again
        for step in steps:
            try:
                target, keeper = os.stat(step["target"]), os.stat(step["keeper"])
            except OSError:
                counts["skipped"] += 1
                continue
            if (target.st_dev, target.st_ino) != (keeper.st_dev, keeper.st_ino):
                counts["skipped"] += 1
                continue
            tmp = self._tmp(step["target"])
            former = (step["dev"], step["ino"])
            try:
                if former in restored:
                    os.link(restored[former], tmp)
                else:
                    shutil.copyfile(step["keeper"], tmp)
                    os.chmod(tmp, step["mode"])
                    os.utime(tmp, ns=(step["mtime_ns"], step["mtime_ns"]))
                os.replace(tmp, step["target"])
                restored.setdefault(former, step["target"])
                counts["restored"] += 1
            except OSError as error:
                self._remove(tmp)
                self.log.error("cannot restore %s: %s", step["target"], error)
                counts["error"] += 1
        return counts

    @staticmethod
    def write(path: str, steps: list[dict]) -> None:
        """Store a plan (mode 600).

        Args:
            path: Plan file.
            steps: Steps.
        """
        with open(path, "w", encoding="utf-8", errors="surrogateescape") as handle:
            json.dump({"kind": "duplicates-link", "steps": steps}, handle, indent=1)
        os.chmod(path, 0o600)

    @staticmethod
    def read(path: str) -> list[dict]:
        """Load a plan.

        Args:
            path: Plan file written by :meth:`write`.

        Returns:
            Its steps.

        Raises:
            ValueError: The file is no duplicates plan.
        """
        with open(path, encoding="utf-8", errors="surrogateescape") as handle:
            data = json.load(handle)
        if not isinstance(data, dict) or data.get("kind") != "duplicates-link":
            raise ValueError(f"not a duplicates plan: {path}")
        return list(data["steps"])

    def _tmp(self, target: str) -> str:
        """Return a temporary name next to a target.

        Args:
            target: Path to replace.

        Returns:
            Hidden name in the same directory.
        """
        folder, name = os.path.split(target)
        return os.path.join(folder, f".{name}{self.TMP}{os.getpid()}")

    @staticmethod
    def _remove(path: str) -> None:
        """Remove a temporary file if it exists.

        Args:
            path: File.
        """
        try:
            os.remove(path)
        except FileNotFoundError:
            pass
