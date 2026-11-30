"""Release 1.28.3: progress lines of the accept step."""
import logging
import os
from pathlib import Path

import pytest

from test_release_1280 import collection, converted, status
from mediatools.core.prompt import Prompt
from mediatools.gifs.command import GifCommand
from mediatools.gifs.commitprogress import CommitProgress


class Clock:
    """A clock that moves only when told."""

    def __init__(self) -> None:
        """Start at 100 s."""
        self.now = 100.0

    def __call__(self) -> float:
        """Return the time.

        Returns:
            Seconds.
        """
        return self.now


def test_progress_line(caplog: pytest.LogCaptureFixture) -> None:
    """A line at most every INTERVAL seconds: done of all, GB, freed, rate, time left, GIF in work.

    Args:
        caplog: Log capture (fixture).
    """
    clock = Clock()
    progress = CommitProgress(logging.getLogger("t"), 4, 4_000_000_000, clock)
    with caplog.at_level(logging.INFO):
        assert not progress.begin("/a/first.gif")
        progress.end(1_000_000_000, 900_000_000)
        clock.now += 10
        assert progress.begin("/a/second.gif")
        assert not progress.begin("/a/second.gif")
    assert caplog.messages == ["  [1/4] 1.0 of 4.0 GB checked, 0.9 GB freed, 100 MB/s, about 0:00:30 left"
                               " - now: second.gif"]
    assert CommitProgress.duration(3725) == "1:02:05"


def test_accept_logs_its_progress(tmp_path: Path, caplog: pytest.LogCaptureFixture,
                                  monkeypatch: pytest.MonkeyPatch) -> None:
    """The accept step announces what it reads, logs progress and a heartbeat while it looks for names.

    Args:
        tmp_path: Temporary directory (fixture).
        caplog: Log capture (fixture).
        monkeypatch: Patcher (fixture).
    """
    root = collection(tmp_path)
    first = converted(root / "a", "x.gif")
    converted(root / "a", "y.gif", b"GIF89a-other", b"vid")
    (root / "_flat").mkdir()
    os.link(first, root / "_flat" / "x.gif")
    monkeypatch.setattr(CommitProgress, "INTERVAL", 0.0)
    command = GifCommand(str)
    items = command.scan(str(root), 0, logging.getLogger("t"))
    with caplog.at_level(logging.INFO):
        assert command.commit(str(root), items, logging.getLogger("t"), Prompt(assume_yes=True)) == 0
    text = "\n".join(caplog.messages)
    assert "checking and removing 2 GIF(s), 0.0 GB to read (a progress line every 0 s)" in text
    assert "  ... looking for further names of the GIFs:" in text
    assert "  [0/2] 0.0 of 0.0 GB checked, 0.0 GB freed" in text and "  [1/2]" in text
    assert status(first) == "committed" and not first.exists()
