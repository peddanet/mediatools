"""Exact and likely duplicate videos of a tree."""
from __future__ import annotations

import contextlib
import hashlib
import logging
import os
import time
from collections import defaultdict

from mediatools.core.durationcache import DurationCache
from mediatools.core.mediatypes import MediaTypes
from mediatools.core.probe import MediaProbe
from mediatools.core.walker import TreeWalker
from mediatools.dupes.hashcache import HashCache
from mediatools.dupes.nametokens import NameTokens

Entry = dict


class DuplicateFinder:
    """Finds videos stored more than once - reads only, changes nothing.

    Every video is looked at once per file (inode): names of one hard-linked
    file are not duplicates, they already share their data.

    * **Exact duplicates**: different files with identical content. Found
      by size, then a quick SHA-256 over size, first and last MiB, then the
      SHA-256 of the whole file (cached by path, size and mtime).
    * **Likely duplicates**: different content, but a shared identifying
      part of the name (:class:`NameTokens`: ID, hash fragment, recording
      time stamp) and the same playing time (difference at most
      :attr:`DURATION_SECONDS` or :attr:`DURATION_SHARE` of the longer one).
      Typical case: one copy was renamed with a prefix, or one was shrunk.
      Tokens shared by more than :attr:`MAX_TOKEN_FILES` files are too
      common to mean anything and are ignored.

    Attributes:
        root: Directory searched.
        log: Logger for progress.
        probe: Reads playing times.
        hashes: Digest cache.
        durations: Playing time cache.
        min_size: Smaller files are left out (bytes).
        hashed: Bytes hashed in full during this run.
    """

    CHUNK = 1024 * 1024
    MAX_TOKEN_FILES = 20
    DURATION_SECONDS = 1.0
    DURATION_SHARE = 0.01
    PROGRESS_SECONDS = 30.0
    SKIP = ("_duplicates",)

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    def __init__(self, root: str, log: logging.Logger, probe: MediaProbe | None = None,
                 hashes: HashCache | None = None, durations: DurationCache | None = None,
                 min_size: int = 0):
        """Store the settings.

        Args:
            root: Directory to search.
            log: Logger for progress.
            probe: Reads playing times; a default one if None.
            hashes: Digest cache, or None for no caching.
            durations: Playing time cache, or None for no caching.
            min_size: Leave out files smaller than this (bytes).
        """
        self.root = root
        self.log = log
        self.probe = probe or MediaProbe()
        self.hashes = hashes
        self.durations = durations
        self.min_size = min_size
        self.hashed = 0
        self._last = 0.0

    # -- inventory -------------------------------------------------------
    def scan(self) -> list[Entry]:
        """List the videos of the tree, one entry per file (inode).

        Returns:
            Entries with ``path`` (first name found), ``names`` (all names
            in the tree), ``size``, ``links`` (hard links in total, also
            outside the tree), ``stat``.
        """
        by_inode: dict[tuple[int, int], Entry] = {}
        walker = TreeWalker(self.SKIP)
        for path in walker.media_files(self.root, MediaTypes.VIDEO):
            try:
                st = os.stat(path)
            except OSError:
                continue
            if st.st_size < self.min_size or st.st_size == 0:
                continue
            key = (st.st_dev, st.st_ino)
            if key in by_inode:
                by_inode[key]["names"].append(path)
            else:
                by_inode[key] = {"path": path, "names": [path], "size": st.st_size,
                                 "links": st.st_nlink, "stat": st}
        return list(by_inode.values())

    # -- exact duplicates ------------------------------------------------
    def quick_hash(self, path: str, size: int) -> str:
        """Hash size, first MiB and last MiB of a file.

        Args:
            path: File.
            size: Its size.

        Returns:
            SHA-256 hex digest.
        """
        digest = hashlib.sha256(str(size).encode())
        fd = os.open(path, os.O_RDONLY)
        try:
            digest.update(os.pread(fd, self.CHUNK, 0))
            if size > 2 * self.CHUNK:
                digest.update(os.pread(fd, self.CHUNK, size - self.CHUNK))
        finally:
            os.close(fd)
        return digest.hexdigest()

    def full_hash(self, entry: Entry) -> str:
        """Hash a whole file (cached).

        Args:
            entry: Inventory entry.

        Returns:
            SHA-256 hex digest.
        """
        cached = self.hashes.get(entry["path"], entry["stat"]) if self.hashes else None
        if cached:
            return cached
        digest = hashlib.sha256()
        with open(entry["path"], "rb") as handle:
            for block in iter(lambda: handle.read(self.CHUNK * 4), b""):
                digest.update(block)
        self.hashed += entry["size"]
        if self.hashes:
            self.hashes.put(entry["path"], entry["stat"], digest.hexdigest())
        return digest.hexdigest()

    def exact(self, entries: list[Entry]) -> list[list[Entry]]:
        """Group files with identical content.

        Args:
            entries: Inventory from :meth:`scan`.

        Returns:
            Groups of at least two files, largest saving first; each entry
            gets ``digest``.
        """
        by_size: dict[int, list[Entry]] = defaultdict(list)
        for entry in entries:
            by_size[entry["size"]].append(entry)
        candidates = [group for group in by_size.values() if len(group) > 1]
        total = sum(len(group) for group in candidates)
        self.log.info("exact duplicates: %i file(s) share their size with another, comparing content", total)
        groups, done = [], 0
        for same_size in candidates:
            by_quick: dict[str, list[Entry]] = defaultdict(list)
            for entry in same_size:
                done += 1
                self._progress(f"compared {done} of {total} files")
                with contextlib.suppress(OSError):
                    by_quick[self.quick_hash(entry["path"], entry["size"])].append(entry)
            for same_quick in (g for g in by_quick.values() if len(g) > 1):
                by_full: dict[str, list[Entry]] = defaultdict(list)
                for entry in same_quick:
                    with contextlib.suppress(OSError):
                        entry["digest"] = self.full_hash(entry)
                        by_full[entry["digest"]].append(entry)
                groups += [g for g in by_full.values() if len(g) > 1]
        if self.hashes:
            self.hashes.save()
        return sorted(groups, key=lambda g: -self.saving(g))

    # -- likely duplicates -----------------------------------------------
    def duration(self, entry: Entry) -> float | None:
        """Return the playing time of a file (cached).

        Args:
            entry: Inventory entry.

        Returns:
            Seconds, or None if unknown.
        """
        if "duration" not in entry:
            value = self.durations.get(entry["path"], entry["stat"]) if self.durations else None
            if value is None:
                value = self.probe.duration(entry["path"])
                if value is not None and self.durations:
                    self.durations.put(entry["path"], entry["stat"], value)
            entry["duration"] = value
        return entry["duration"]

    def same_length(self, first: Entry, second: Entry) -> bool:
        """Tell whether two files have the same playing time.

        Args:
            first: Inventory entry.
            second: Inventory entry.

        Returns:
            True if both are known and differ by at most the tolerance.
        """
        one, two = self.duration(first), self.duration(second)
        if one is None or two is None:
            return False
        return abs(one - two) <= max(self.DURATION_SECONDS, self.DURATION_SHARE * max(one, two))

    def likely(self, entries: list[Entry], exact: list[list[Entry]]) -> list[list[Entry]]:
        """Group files with a shared name token and the same playing time.

        Args:
            entries: Inventory from :meth:`scan`.
            exact: Exact groups (pairs within one of them are left out).

        Returns:
            Groups of at least two files, largest saving first.
        """
        same_content = {id(e): n for n, group in enumerate(exact) for e in group}
        by_token: dict[str, list[Entry]] = defaultdict(list)
        for entry in entries:
            for token in NameTokens.of(entry["path"]):
                by_token[token].append(entry)
        pairs = [(a, b) for group in by_token.values() if 1 < len(group) <= self.MAX_TOKEN_FILES
                 for i, a in enumerate(group) for b in group[i + 1:]
                 if same_content.get(id(a), -1) != same_content.get(id(b), -2)]
        self.log.info("likely duplicates: %i pair(s) share an identifying name part, "
                      "comparing playing times", len(pairs))
        parent: dict[int, int] = {}
        members: dict[int, Entry] = {}

        def root_of(key: int) -> int:
            """Return the representative of a group (union-find with path halving).

            Args:
                key: Entry identity.

            Returns:
                Identity of the group representative.
            """
            while parent.setdefault(key, key) != key:
                parent[key] = parent[parent[key]]
                key = parent[key]
            return key

        for number, (first, second) in enumerate(pairs, 1):
            self._progress(f"compared {number} of {len(pairs)} pairs")
            if self.same_length(first, second):
                members[id(first)], members[id(second)] = first, second
                parent[root_of(id(first))] = root_of(id(second))
        if self.durations:
            self.durations.save()
        groups: dict[int, list[Entry]] = defaultdict(list)
        for key, entry in members.items():
            groups[root_of(key)].append(entry)
        return sorted((g for g in groups.values() if len(g) > 1), key=lambda g: -self.saving(g))

    # -- helpers ---------------------------------------------------------
    @staticmethod
    def saving(group: list[Entry]) -> int:
        """Return the bytes freed if only the smallest file of a group stayed.

        Args:
            group: Files of one group.

        Returns:
            Sum of all sizes minus the smallest.
        """
        sizes = [entry["size"] for entry in group]
        return sum(sizes) - min(sizes)

    def _progress(self, text: str) -> None:
        """Log a progress line at most every :attr:`PROGRESS_SECONDS`.

        Args:
            text: What has been done so far.
        """
        now = time.monotonic()
        if now - self._last >= self.PROGRESS_SECONDS:
            self._last = now
            self.log.info("  … %s (%.1f GB read in full)", text, self.hashed / 1e9)
