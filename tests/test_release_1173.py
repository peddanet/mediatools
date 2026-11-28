"""1.17.3: frame timing passed through, watchdogs for ffmpeg, failure reason in the database."""
import contextlib
import logging
import os
import sqlite3
import stat
import time
from collections.abc import Callable
from pathlib import Path

from conftest import make_file
from test_release_129 import FailingEncoder
from test_shrink_run import build, videos
from mediatools.shrink import ShrinkDatabase
from mediatools.shrink.encoder import HevcEncoder

LOG = logging.getLogger("test")


class TenSeconds:
    """Probe double: every file lasts 10 s and has a video stream."""

    @staticmethod
    def duration(_path: str) -> float:
        """Report 10 s.

        Returns:
            Always 10.0.
        """
        return 10.0

    @staticmethod
    def has_video(_path: str) -> bool:
        """Report a video stream.

        Returns:
            Always True.
        """
        return True


def fake_ffmpeg(path: Path, body: str) -> str:
    """Write an executable stand-in for ffmpeg.

    Args:
        path: Script file.
        body: Shell commands after the shebang line.

    Returns:
        The path as string.
    """
    path.write_text("#!/bin/sh\n" + body + "\n", encoding="utf-8")
    path.chmod(path.stat().st_mode | stat.S_IXUSR)
    return str(path)


class QuickEncoder(HevcEncoder):
    """Encoder whose watchdogs react within a second."""

    STALL_SECONDS = 0.6
    WATCH_INTERVAL = 0.05
    KILL_GRACE = 2.0


class DuplicateOnlyEncoder(QuickEncoder):
    """Quick encoder whose stall check never acts during a test."""

    STALL_SECONDS = 600.0


class ImpatientEncoder(QuickEncoder):
    """Quick encoder with a short grace period before SIGKILL."""

    KILL_GRACE = 0.3


def quick(ffmpeg: str, kind: type[QuickEncoder] = QuickEncoder) -> HevcEncoder:
    """Return a quick encoder for a stand-in ffmpeg.

    Args:
        ffmpeg: Path of the stand-in.
        kind: Encoder class.

    Returns:
        Encoder without niceness (the stand-in needs no ``nice``).
    """
    return kind(probe=TenSeconds(), logger=LOG, ffmpeg=ffmpeg,  # type: ignore[arg-type]
                niceness=0)


def test_frame_timing_is_passed_through() -> None:
    """Every source frame is written once with its own time stamp."""
    cmd = HevcEncoder(niceness=0).command("in.mp4", "out.mp4")
    assert cmd[cmd.index("-fps_mode") + 1] == "passthrough"
    assert cmd.index("-i") < cmd.index("-fps_mode") < cmd.index("out.mp4")   # output option


def test_stall_watchdog_stops_a_hanging_ffmpeg(tmp_path: Path) -> None:
    """ffmpeg whose position does not advance is stopped; the reason is kept.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    src = make_file(tmp_path / "in.mp4")
    hang = fake_ffmpeg(tmp_path / "ffmpeg_hang", "echo out_time_us=0\nexec sleep 60")
    enc = quick(hang)
    started = time.monotonic()
    assert not enc.encode(src, str(tmp_path / "out.mp4"))
    assert time.monotonic() - started < 30                   # not the 60 s of the stand-in
    assert enc.failure.startswith("no progress for 0.01 min") and not enc.aborted
    assert os.path.exists(tmp_path / "out.mp4.ffmpeg.log")   # kept for the caller


def test_stall_watchdog_needs_a_real_advance(tmp_path: Path) -> None:
    """A crawling position (less than 1 s of video per period) counts as no progress.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    src = make_file(tmp_path / "in.mp4")
    crawl = fake_ffmpeg(tmp_path / "ffmpeg_crawl",
                        "i=0\nwhile [ $i -lt 400 ]; do echo out_time_us=$((i * 100)); "
                        "i=$((i + 1)); sleep 0.05; done")
    enc = quick(crawl)
    assert not enc.encode(src, str(tmp_path / "out.mp4"))
    assert enc.failure.startswith("no progress")


def test_steady_progress_is_not_stopped(tmp_path: Path) -> None:
    """An ffmpeg that advances steadily runs to its end.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    src = make_file(tmp_path / "in.mp4", b"i" * 100)
    dst = tmp_path / "out.mp4"
    steady = fake_ffmpeg(tmp_path / "ffmpeg_steady",
                         "i=0\nwhile [ $i -lt 20 ]; do echo out_time_us=$((i * 500000)); "
                         f"i=$((i + 1)); sleep 0.05; done\nprintf data > '{dst}'")
    enc = quick(steady)
    seen: list[float] = []
    assert enc.encode(src, str(dst), seen.append)
    assert not enc.failure and max(seen) == 0.95


def test_duplicate_watchdog_stops_frame_rate_fault(tmp_path: Path) -> None:
    """Mass duplicated frames stop ffmpeg at once, with the counts as reason.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    src = make_file(tmp_path / "in.mp4")
    dup = fake_ffmpeg(tmp_path / "ffmpeg_dup",
                      "echo frame=4446\necho dup_frames=4440\necho out_time_us=49000\nexec sleep 60")
    enc = quick(dup, DuplicateOnlyEncoder)                    # only the duplicate check may act
    started = time.monotonic()
    assert not enc.encode(src, str(tmp_path / "out.mp4"))
    assert time.monotonic() - started < 30
    assert enc.failure == "ffmpeg duplicated 4440 of 4446 frames (frame-rate fault of the source)"


def test_few_duplicates_are_tolerated(tmp_path: Path) -> None:
    """Some duplicated frames (below either limit) do not stop ffmpeg.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    src = make_file(tmp_path / "in.mp4", b"i" * 100)
    dst = tmp_path / "out.mp4"
    some = fake_ffmpeg(tmp_path / "ffmpeg_some",
                       "echo frame=10000\necho dup_frames=2000\necho frame=100\n"
                       "echo dup_frames=50\necho out_time_us=9900000\necho out_time_us=x\n"
                       f"printf data > '{dst}'")
    enc = quick(some)
    assert enc.encode(src, str(dst)) and not enc.failure


def test_sigkill_after_grace(tmp_path: Path) -> None:
    """An ffmpeg that ignores SIGTERM is killed after the grace period.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    src = make_file(tmp_path / "in.mp4")
    stubborn = fake_ffmpeg(tmp_path / "ffmpeg_stubborn",
                           "trap '' TERM\necho out_time_us=0\nwhile :; do sleep 0.1; done")
    enc = quick(stubborn, ImpatientEncoder)
    assert not enc.encode(src, str(tmp_path / "out.mp4"))
    assert enc.failure.startswith("no progress")


class WatchdogEncoder(FailingEncoder):
    """Encoder double whose failure carries a watchdog reason.

    Attributes:
        failure: Reason of the last failed encode, else empty.
    """

    def __init__(self, fail: str) -> None:
        """Configure the double.

        Args:
            fail: File name whose encode fails.
        """
        super().__init__(fail)
        self.failure = ""

    def encode(self, src: str, dst: str,
               on_progress: Callable[[float], None] | None = None) -> bool:
        """Fail like :class:`FailingEncoder` and name the reason.

        Args:
            src: Input file.
            dst: Output file.
            on_progress: Progress callback.

        Returns:
            False for the configured name.
        """
        self.failure = "no progress for 10 min (position 0.0 s)" if os.path.basename(
            src) == self.fail else ""
        return super().encode(src, dst, on_progress)


def reason(folder: Path, name: str) -> str:
    """Read the recorded failure reason of a file.

    Args:
        folder: Directory holding the database.
        name: File name.

    Returns:
        The reason column.
    """
    with contextlib.closing(sqlite3.connect(folder / ShrinkDatabase.NAME)) as conn:
        return conn.execute("SELECT reason FROM failures WHERE name = ?", (name,)).fetchone()[0]


def test_failure_reason_reaches_the_database(tmp_path: Path) -> None:
    """The watchdog's reason replaces the generic cause; without one it stays.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    videos(tmp_path)
    shrinker, _encoder = build(tmp_path, encoder=WatchdogEncoder("medium.mp4"))
    assert shrinker.run() == 2
    assert reason(tmp_path / "c/a", "medium.mp4") == "no progress for 10 min (position 0.0 s)"
    videos(tmp_path / "other")
    plain, _encoder = build(tmp_path / "other", encoder=FailingEncoder("medium.mp4"))
    assert plain.run() == 2
    assert reason(tmp_path / "other/c/a", "medium.mp4") == "encode or validation failed"
