"""1.23.0: ``shrink --media gif`` runs GIFs through the shrink job machinery; ``--accept`` removes them."""
import argparse
import logging
import os
import subprocess  # nosec B404 - test helper runs ffmpeg with an argument list
from pathlib import Path

import pytest

from test_gif_signals import output
from test_release_1200 import needs_svt
from mediatools.cli import main
from mediatools.core.config import Config
from mediatools.gifs import GifCommand, GifRecords
from mediatools.gifs.shrinker import GifEncoder, GifShrinker
from mediatools.shrink.options import ShrinkOptions

LOG = logging.getLogger("test")


def make_gif(path: Path, size: str = "200x150", seconds: int = 1) -> Path:
    """Write a small dithered GIF.

    Args:
        path: Target.
        size: Width x height.
        seconds: Length.

    Returns:
        The path.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"testsrc2=s={size}:r=10:d={seconds}",  # nosec
                    "-vf", "split[x][y];[x]palettegen[p];[y][p]paletteuse", str(path)], check=True, timeout=120)
    return path


@needs_svt
def test_gif_run_and_accept(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """GIFs become videos in a shrink run with the shrink result table; --accept removes them.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    root = tmp_path / "c"
    first = make_gif(root / "a/g1.gif", seconds=2)
    make_gif(root / "a/g2.gif")
    (root / "b").mkdir()
    os.link(first, root / "b/copy.gif")
    make_gif(root / "b/tiny.gif", size="40x40")
    args = ["shrink", str(root), "--media", "gif", "--min-size", "1K", "--foreground", "--yes", "--jobs", "2"]
    assert main(args) == 0
    out = output(capsys)
    assert "mode: GIFs to AV1 videos next to them" in out and "encoding up to 2 GIFs at the same time" in out
    assert "converted: 2 (of them 0 existing x.mp4 adopted, 0 broken x.mp4 replaced, 0 under a free name" in out
    assert "smaller than 64x64: 1" in out and "│ gif " in out
    assert os.stat(root / "b/copy.mp4").st_ino == os.stat(root / "a/g1.mp4").st_ino
    assert GifRecords(str(root / "b")).all()["tiny.gif"]["status"] == "small"
    assert main(args) == 0                                                # resumed: nothing left
    assert "name next to an x.mp4 of another size) | left out before (converted earlier or failed): 3" \
        in output(capsys)
    assert main(["shrink", str(root), "--media", "gif", "--accept", "--min-size", "1K", "--yes"]) == 0
    out = output(capsys)
    assert "3 name(s) deleted" in out
    assert not first.exists() and not (root / "b/copy.gif").exists() and (root / "b/tiny.gif").exists()


def test_accept_needs_gif_media(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """--accept without --media gif is refused: reviewed video copies are not handled yet.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    (tmp_path / "c").mkdir()
    assert main(["shrink", str(tmp_path / "c"), "--accept"]) == 2
    assert "--accept works with --media gif" in output(capsys)


class FakeConverter:
    """GifConverter stand-in with a fixed answer."""

    ffmpeg, ffprobe, timeout = "ffmpeg", "ffprobe", 5

    def __init__(self, answer: tuple[bool, str] = (True, "")) -> None:
        """Remember the answer.

        Args:
            answer: Result of :meth:`convert`.
        """
        self.answer = answer
        self.aborted = False

    def convert(self, _gif: str, target: str, _on_progress: object = None) -> tuple[bool, str]:
        """Return the fixed answer, writing a small video when it is ok.

        Args:
            target: Video path.

        Returns:
            The answer.
        """
        if self.answer[0]:
            Path(target).write_bytes(b"v" * 10)
        return self.answer

    def abort(self) -> None:
        """Remember the abort."""
        self.aborted = True


def shrinker_for(folder: Path, answer: tuple[bool, str]) -> tuple[GifShrinker, Path]:
    """Build a GIF shrinker over one fake GIF.

    Args:
        folder: Folder of the GIF.
        answer: Answer of the fake converter.

    Returns:
        The planned shrinker and the GIF.
    """
    gif = folder / "x.gif"
    folder.mkdir(parents=True, exist_ok=True)
    gif.write_bytes(b"G" * 5000)
    encoder = GifEncoder(FakeConverter(answer))  # type: ignore[arg-type]
    shrinker = GifShrinker(str(folder), LOG, ShrinkOptions(extensions=frozenset({".gif"})),
                           GifCommand(str), 0, encoder)
    assert shrinker.plan() == [(str(gif), 5000)]
    return shrinker, gif


def test_complete_records_refusals_and_skips_aborts(tmp_path: Path) -> None:
    """A refusal is recorded with its reason; an aborted GIF is not recorded at all.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    shrinker, gif = shrinker_for(tmp_path / "f", (False, "failed: ffmpeg: boom"))
    out, database = shrinker._prepare(str(gif), 5000)                               # pylint: disable=W0212
    ok = shrinker.encoder.encode(str(gif), out)
    shrinker._complete(str(gif), 5000, out, database, ok, None, 1.0, 1,            # pylint: disable=W0212
                       shrinker.encoder.failure)
    assert GifRecords(str(tmp_path / "f")).all()["x.gif"]["status"] == "failed"
    assert shrinker.found["failed"] == [str(gif)]
    shrinker, gif = shrinker_for(tmp_path / "i", (False, "interrupted: stopped by the user"))
    out, database = shrinker._prepare(str(gif), 5000)                               # pylint: disable=W0212
    shrinker._complete(str(gif), 5000, out, database, False, None, 1.0, 1,          # pylint: disable=W0212
                       "interrupted: stopped by the user")
    assert not GifRecords(str(tmp_path / "i")).all()
    shrinker, gif = shrinker_for(tmp_path / "t", (True, ""))
    (tmp_path / "t/x.mp4").symlink_to("elsewhere.mp4")                  # since 1.30.0: a regular x.mp4 is checked
    assert shrinker._prepare(str(gif), 5000) is None                                # pylint: disable=W0212
    assert GifRecords(str(tmp_path / "t")).all()["x.gif"]["status"] == "taken"
    assert shrinker._prepare(str(tmp_path / "t/other.gif"), 1) is None             # pylint: disable=W0212
    assert not shrinker._broken(str(gif), 5000)                                     # pylint: disable=W0212


def test_encoder_clone_abort_and_jobs(tmp_path: Path) -> None:
    """Each slot gets its own converter; abort reaches it; jobs come from option, setting or CPU count.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    encoder = GifEncoder()
    clone = encoder.clone()
    assert clone.converter is not encoder.converter
    encoder.abort()
    assert encoder.aborted and encoder.converter.stopped() and not clone.converter.stopped()
    seen: list = []
    fake = GifEncoder(FakeConverter())  # type: ignore[arg-type]
    assert fake.encode(str(tmp_path / "a.gif"), str(tmp_path / "a.mp4"), seen.append) and seen == [1.0]
    config = Config()
    assert GifShrinker.jobs(argparse.Namespace(jobs=3), config) == 3
    assert GifShrinker.jobs(argparse.Namespace(jobs=None), config) == max(1, (os.cpu_count() or 4) // 4)
    config.parser.read_string("[shrink]\ngif_jobs = 5\n")
    assert GifShrinker.jobs(argparse.Namespace(jobs=None), config) == 5
