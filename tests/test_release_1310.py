"""Release 1.31.0: GIFs that show a single image stay GIFs; --reject-still takes back earlier conversions."""
import logging
import os
import subprocess
from pathlib import Path

import pytest

from conftest import needs_ffmpeg
from test_release_1200 import make_gif, needs_svt, output
from test_release_1280 import collection, converted, status
from mediatools.cli import Cli, main
from mediatools.core.prompt import Prompt
from mediatools.gifs.command import GifCommand
from mediatools.gifs.converter import GifConverter
from mediatools.gifs.records import GifRecords
from mediatools.gifs.rejecter import GifRejecter
from mediatools.gui.catalog import CommandCatalog


def gif_of(path: Path, source: str, frames: int) -> bytes:
    """Write a GIF with ffmpeg and return its bytes.

    Args:
        path: Target file (folders are created).
        source: lavfi source, e.g. ``color=red:s=80x80`` or ``testsrc=s=80x80``.
        frames: Number of frames.

    Returns:
        The content of the GIF.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"{source}:d=2", "-r", "10",
                    "-frames:v", str(frames), str(path)], check=True, timeout=120)
    return path.read_bytes()


@needs_ffmpeg
def test_still_detection(tmp_path: Path) -> None:
    """One frame and equal frames are still images; motion is not; an unreadable file is not.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    converter = GifConverter()
    gif_of(tmp_path / "one.gif", "color=red:s=80x80", 1)
    gif_of(tmp_path / "same.gif", "color=red:s=80x80", 12)
    gif_of(tmp_path / "moving.gif", "testsrc=s=80x80", 12)
    (tmp_path / "broken.gif").write_bytes(b"GIF89a-broken")
    assert converter.still(str(tmp_path / "one.gif")) and converter.still(str(tmp_path / "same.gif"))
    assert not converter.still(str(tmp_path / "moving.gif")) and not converter.still(str(tmp_path / "broken.gif"))
    assert converter.refusal(str(tmp_path / "same.gif")) == GifConverter.STILL
    assert converter.refusal(str(tmp_path / "moving.gif")) == ""


@needs_ffmpeg
def test_existing_video_of_a_still_is_not_adopted(tmp_path: Path) -> None:
    """An x.mp4 next to a still image is neither adopted nor touched.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    gif = tmp_path / "s.gif"
    gif_of(gif, "color=blue:s=80x80", 8)
    (tmp_path / "s.mp4").write_bytes(b"some video")
    item = {"path": str(gif), "size": gif.stat().st_size, "kind": "plain", "row": None,
            "names": [{"path": str(gif), "kind": "plain", "row": None}]}
    result = GifCommand(str)._convert_item(item)  # type: ignore[arg-type]  # pylint: disable=protected-access
    assert result[1:] == ("still", GifConverter.STILL)
    assert (tmp_path / "s.mp4").read_bytes() == b"some video" and status(gif) == "still"


@needs_svt
def test_shrink_run_leaves_still_images(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """A run converts the moving GIF and leaves the still one as a GIF, counted apart.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    root = tmp_path / "c"
    moving = make_gif(root / "m.gif", seconds=2)
    still = root / "s.gif"
    gif_of(still, "color=green:s=96x96", 20)
    args = ["shrink", str(root), "--media", "gif", "--min-size", "1K", "--foreground", "--yes", "--jobs", "1"]
    assert main(args) == 0
    out = output(capsys)
    assert "single image (stays a GIF): 1" in out and "converted: 1" in out
    assert status(still) == "still" and not (root / "s.mp4").exists()
    assert status(moving) == "converted" and (root / "m.mp4").exists()
    assert main(args) == 0 and "converted: 0" in output(capsys)          # a still image is not tried again


@needs_ffmpeg
def test_reject_still_takes_back_conversions(tmp_path: Path, capsys: pytest.CaptureFixture,
                                             monkeypatch: pytest.MonkeyPatch) -> None:
    """--reject-still deletes the videos of converted still images, keeps the GIFs, marks them 'still'.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
        monkeypatch: Patcher (fixture).
    """
    root = collection(tmp_path)
    still = converted(root / "a", "s.gif", gif_of(tmp_path / "src" / "s.gif", "color=red:s=80x80", 10))
    moving = converted(root / "a", "m.gif", gif_of(tmp_path / "src" / "m.gif", "testsrc=s=80x80", 10))
    os.link(still, root / "a" / "t.gif")
    os.link(root / "a" / "s.mp4", root / "a" / "t.mp4")
    GifRecords(str(root / "a")).put("t.gif", size=still.stat().st_size, status="converted", video="t.mp4",
                                    video_size=(root / "a" / "s.mp4").stat().st_size)
    monkeypatch.setattr(GifRejecter, "HEARTBEAT", 0.0)
    assert main(["shrink", str(root), "--media", "gif", "--reject-still", "--yes"]) == 0
    out = output(capsys)
    assert "checking 2 converted GIF(s) for single images" in out and "2 of 2 checked, 1 single image(s)" in out
    assert status(still) == "still" and status(root / "a" / "t.gif") == "still" and still.exists()
    assert not (root / "a" / "s.mp4").exists() and not (root / "a" / "t.mp4").exists()
    row = GifRecords(str(root / "a")).all()["s.gif"]
    assert row["reason"] == GifConverter.STILL
    assert status(moving) == "converted" and (root / "a" / "m.mp4").exists()
    assert main(["shrink", str(root), "--media", "gif", "--reject-still", "--yes"]) == 0
    assert "no single image among the converted GIFs" in output(capsys)


def test_reject_still_options_and_form(tmp_path: Path) -> None:
    """--reject-still goes alone and only with --media gif; the job form does not offer it.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    root = collection(tmp_path)
    for extra in (["--reject-all"], ["--accept"], ["--reject", str(root / "x.gif")]):
        assert main(["shrink", str(root), "--media", "gif", "--reject-still", *extra]) == 2
    assert main(["shrink", str(root), "--reject-still"]) == 2
    spec = CommandCatalog(Cli().parser).command("shrink")
    assert spec.option("--reject-still") is None
    rejecter = GifRejecter(GifCommand(str), logging.getLogger("t"))
    assert rejecter.reject_still(str(root), str(root), 0, Prompt(assume_yes=True)) == 0
