"""Progress lines of the accept step (``--commit`` / ``shrink --media gif --accept``)."""
from __future__ import annotations

import logging
import os
import time
from collections.abc import Callable


class CommitProgress:
    """Logs where a long accept run stands, at most every :attr:`INTERVAL` seconds.

    The accept step reads every GIF once more (SHA-256 against the
    recorded value) before it removes it - for thousands of GIFs hundreds of
    GB. The line has the shape of the shrink progress line: GIFs done of
    all, GB checked of all, GB freed, the reading rate, the time left and
    the GIF in work (since 1.28.3; before, nothing was printed between the
    question and the result).

    Attributes:
        log: Logger.
        total: GIF files of the run.
        total_bytes: Their bytes.
        done: GIF files finished (removed, linked or skipped).
        done_bytes: Their bytes.
        freed: Bytes freed so far.
        clock: Monotonic clock (replaceable in tests).
        start: Start of the run.
        last: Time of the last line.
        INTERVAL: Seconds between two lines.
    """

    INTERVAL = 5.0

    def __init__(self, log: logging.Logger, total: int, total_bytes: int,
                 clock: Callable[[], float] = time.monotonic):
        """Start counting.

        Args:
            log: Logger.
            total: GIF files of the run.
            total_bytes: Their bytes.
            clock: Monotonic clock.
        """
        self.log = log
        self.total = total
        self.total_bytes = total_bytes
        self.done = 0
        self.done_bytes = 0
        self.freed = 0
        self.clock = clock
        self.start = self.last = clock()

    def begin(self, path: str) -> bool:
        """Note the GIF that is checked next; log a line if it is time.

        Args:
            path: First name of the GIF.

        Returns:
            True if a line was logged.
        """
        now = self.clock()
        if now - self.last < self.INTERVAL:
            return False
        self.last = now
        elapsed = max(now - self.start, 1e-6)
        rate = self.done_bytes / elapsed
        left = (self.total_bytes - self.done_bytes) / max(rate, 1)
        self.log.info("  [%i/%i] %.1f of %.1f GB checked, %.1f GB freed, %.0f MB/s, about %s left - now: %s",
                      self.done, self.total, self.done_bytes / 1e9, self.total_bytes / 1e9, self.freed / 1e9,
                      rate / 1e6, self.duration(left), os.path.basename(path))
        return True

    def end(self, size: int, freed: int) -> None:
        """Count a finished GIF.

        Args:
            size: Its bytes (read for the check).
            freed: Bytes freed by it (0 if it was skipped).
        """
        self.done += 1
        self.done_bytes += size
        self.freed += freed

    @staticmethod
    def duration(seconds: float) -> str:
        """Format a duration.

        Args:
            seconds: Seconds.

        Returns:
            ``H:MM:SS``.
        """
        whole = int(seconds)
        return f"{whole // 3600}:{whole // 60 % 60:02d}:{whole % 60:02d}"
