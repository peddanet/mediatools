"""1.17.4: an output that is not smaller never replaces the original."""
import contextlib
import logging
import os
import sqlite3
from collections.abc import Callable
from pathlib import Path

import pytest

from test_shrink_run import FakeEncoder, build, read, videos
from mediatools.shrink import ShrinkDatabase, ShrinkOptions
from mediatools.shrink.jobspec import JobSpec
from mediatools.shrink.logbackfill import LogBackfill


class GrowingEncoder(FakeEncoder):
    """Encoder double whose output for one name is larger than the input."""

    def __init__(self, grow: str) -> None:
        """Configure the double.

        Args:
            grow: File name whose output is larger than the original.
        """
        super().__init__()
        self.grow = grow

    def encode(self, src: str, dst: str,
               on_progress: Callable[[float], None] | None = None) -> bool:
        """Write a larger output for the configured name.

        Args:
            src: Input file.
            dst: Output file.
            on_progress: Progress callback.

        Returns:
            True (the output is valid).
        """
        if os.path.basename(src) != self.grow:
            return super().encode(src, dst, on_progress)
        self.calls.append(self.grow)
        Path(dst).write_bytes(b"g" * (os.path.getsize(src) + 1))
        return True


def failure_row(folder: Path, name: str) -> tuple[str, str]:
    """Read status and reason of a recorded failure.

    Args:
        folder: Directory holding the database.
        name: File name.

    Returns:
        ``(status, reason)``.
    """
    with contextlib.closing(sqlite3.connect(folder / ShrinkDatabase.NAME)) as conn:
        return conn.execute("SELECT status, reason FROM failures WHERE name = ?", (name,)).fetchone()


def test_larger_output_keeps_the_original(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The original stays, the output is removed, the video is noted as LARGER.

    Args:
        tmp_path: Temporary directory (fixture).
        caplog: Log capture (fixture).
    """
    paths = videos(tmp_path)
    shrinker, _encoder = build(tmp_path, encoder=GrowingEncoder("medium.mp4"))
    with caplog.at_level(logging.INFO, logger="test"):
        assert shrinker.run() == 0                       # nothing failed
    assert read(paths["medium.mp4"]) == b"m" * 100
    assert read(paths["large.mp4"]) == b"shrunk:large.mp4"
    assert not any(name.startswith("medium") for _d, _s, files in os.walk(tmp_path / "c")
                   for name in files if name != "medium.mp4")
    assert shrinker.stats["larger"] == 1 and shrinker.found["larger"] == [paths["medium.mp4"]]
    assert failure_row(tmp_path / "c/a", "medium.mp4") == (
        "LARGER", "output not smaller than the original (0.0 MB -> 0.0 MB)")
    assert "output not smaller than the original" in caplog.text
    assert "not smaller, kept: 1" in caplog.text and "LARGER (output not smaller" in caplog.text
    assert not ShrinkDatabase(str(tmp_path / "c/a")).is_done(paths["medium.mp4"])


def test_larger_video_is_left_out_until_retry(tmp_path: Path) -> None:
    """A LARGER video is not encoded again unless --retry-failed is given.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    videos(tmp_path)
    shrinker, _encoder = build(tmp_path, encoder=GrowingEncoder("medium.mp4"))
    assert shrinker.run() == 0
    again, encoder = build(tmp_path)
    assert again.run() == 0 and "medium.mp4" not in encoder.calls
    assert again.stats["failed_before"] == 1
    retry, encoder = build(tmp_path, ShrinkOptions(retry_failed=True))
    assert retry.run() == 0 and encoder.calls == ["medium.mp4"]


def test_review_mode_keeps_a_larger_copy(tmp_path: Path) -> None:
    """Review mode replaces nothing, so a larger copy is kept for comparison.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    videos(tmp_path)
    shrinker, _encoder = build(tmp_path, ShrinkOptions(keep_copies=True),
                               encoder=GrowingEncoder("medium.mp4"))
    assert shrinker.run() == 0
    assert shrinker.stats["larger"] == 0 and shrinker.stats["copies"] == 3


def test_larger_counts_as_read() -> None:
    """A LARGER row cost an encode: job progress and log backfill know it."""
    assert "LARGER" in JobSpec.READ and "LARGER" in LogBackfill.STATUSES
