"""Release 1.32.0: an existing x.mp4 is adopted by size, playing time and pictures, not by frame count."""
import os
import subprocess  # nosec B404 - test fixtures run ffmpeg
from pathlib import Path

import pytest

from test_release_1200 import make_gif, needs_svt, output
from mediatools.cli import main
from mediatools.gifs.command import GifCommand
from mediatools.gifs.converter import GifConverter
from mediatools.gifs.records import GifRecords
from mediatools.gifs.videomatch import VideoMatch


def fixed_rate(gif: Path, video: Path, scale: str = "") -> Path:
    """Write a video of a GIF at 30 frames per second, as other tools do.

    Args:
        gif: The GIF.
        video: Target.
        scale: ``W:H`` to scale to, or "" for the GIF's size (padded to even).

    Returns:
        The video.
    """
    size = f"scale={scale}" if scale else GifConverter.PAD
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-i", str(gif), "-r", "30", "-vf", size,  # nosec B603 B607
                    "-c:v", "libsvtav1", "-crf", "35", "-pix_fmt", "yuv420p", str(video)],
                   check=True, timeout=120)
    return video


def run(root: Path, capsys: pytest.CaptureFixture) -> str:
    """Run the GIF job in the foreground.

    Args:
        root: Collection.
        capsys: Output capture.

    Returns:
        What it printed.
    """
    assert main(["shrink", str(root), "--media", "gif", "--min-size", "1K", "--foreground", "--yes",
                 "--jobs", "1"]) == 0
    return output(capsys)


@needs_svt
def test_video_match(tmp_path: Path) -> None:
    """A fixed-rate copy matches; another animation and broken files do not.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    gif = make_gif(tmp_path / "g.gif", seconds=2)
    video = fixed_rate(gif, tmp_path / "g.mp4")
    match = GifConverter().matcher()
    assert abs(match.duration(str(gif)) - match.duration(str(video))) < 0.1
    assert match.rate(str(video)) == "30/1"
    assert match.similarity(str(gif), str(video), (98, 66)) >= VideoMatch.MIN_SSIM
    other = tmp_path / "o.mp4"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "mandelbrot=s=98x66:r=30",  # nosec
                    "-t", "2", "-c:v", "libsvtav1", "-pix_fmt", "yuv420p", str(other)], check=True, timeout=120)
    assert match.similarity(str(gif), str(other), (98, 66)) < 0.6
    junk = tmp_path / "junk.mp4"
    junk.write_bytes(b"x" * 100)
    assert match.duration(str(junk)) == 0.0 and match.rate(str(junk)) == "25/1"
    assert match.similarity(str(gif), str(junk), (98, 66)) == 0.0
    assert GifConverter().adopt(str(gif), str(video)) == ""
    assert GifConverter.fallback(GifConverter().adopt(str(gif), str(junk))) == "replace"


@needs_svt
def test_adopt_fixed_rate_and_recheck_old_rows(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """A row left 'taken' by the frame-count rule is checked again and its fixed-rate video adopted.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    root = tmp_path / "c"
    gif = make_gif(root / "a" / "g.gif", seconds=2)
    fixed_rate(gif, root / "a" / "g.mp4")
    old = GifConverter.CHECKED + ", the existing x.mp4 has 60 frame(s), the GIF 20"
    GifRecords(str(gif.parent)).put("g.gif", size=gif.stat().st_size, status="taken", reason=old)
    out = run(root, capsys)
    assert "converted: 1 (of them 1 existing x.mp4 adopted, 0 broken x.mp4 replaced, 0 under a free name" in out
    row = GifRecords(str(gif.parent)).all()["g.gif"]
    assert row["status"] == "converted" and row["reason"] == GifCommand.ADOPTED and row["video"] == "g.mp4"


@needs_svt
def test_other_size_gets_own_name(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """An x.mp4 of another size stays; the GIF gets its own video under a free name; reject and accept use it.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    root = tmp_path / "c"
    gif = make_gif(root / "a" / "g.gif", seconds=2)
    os.link(gif, root / "a" / "h.gif")
    foreign = fixed_rate(gif, root / "a" / "g.mp4", "80:64").read_bytes()
    out = run(root, capsys)
    assert "1 under a free name next to an x.mp4 of another size" in out
    rows = GifRecords(str(gif.parent)).all()
    assert rows["g.gif"]["video"] == "g~2.mp4" and rows["h.gif"]["video"] == "h.mp4"
    assert rows["g.gif"]["reason"] == GifCommand.HOW["own"]
    assert os.stat(root / "a" / "g~2.mp4").st_ino == os.stat(root / "a" / "h.mp4").st_ino
    assert (root / "a" / "g.mp4").read_bytes() == foreign
    assert main(["shrink", str(root), "--media", "gif", "--reject", str(gif), "--yes"]) == 0
    assert not (root / "a" / "g~2.mp4").exists() and not (root / "a" / "h.mp4").exists()
    assert (root / "a" / "g.mp4").read_bytes() == foreign                         # never the foreign video
    capsys.readouterr()
    for name in ("g.gif", "h.gif"):                                               # as if never rejected
        GifRecords(str(gif.parent)).put(name, size=gif.stat().st_size, status="taken", reason="")
    run(root, capsys)
    assert main(["shrink", str(root), "--media", "gif", "--accept", "--min-size", "1K", "--yes"]) == 0
    assert not gif.exists() and (root / "a" / "g~2.mp4").is_file()
    assert (root / "a" / "g.mp4").read_bytes() == foreign


@needs_svt
def test_broken_video_is_replaced(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """A broken x.mp4 gives way to the conversion, under every name of the GIF.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    root = tmp_path / "c"
    gif = make_gif(root / "a" / "g.gif", seconds=2)
    os.link(gif, root / "a" / "h.gif")
    (root / "a" / "g.mp4").write_bytes(b"broken" * 10)
    os.link(root / "a" / "g.mp4", root / "a" / "h.mp4")
    out = run(root, capsys)
    assert "1 broken x.mp4 replaced" in out
    video = root / "a" / "g.mp4"
    assert video.read_bytes()[:6] != b"broken" and os.stat(video).st_ino == os.stat(root / "a" / "h.mp4").st_ino
    rows = GifRecords(str(gif.parent)).all()
    assert rows["h.gif"]["status"] == "converted" and rows["h.gif"]["reason"] == GifCommand.HOW["replaced"]


@needs_svt
def test_alias_convert_uses_the_same_rules(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """``gif --convert`` replaces a broken video and gives a GIF next to another size its own name.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    folder = tmp_path / "c"
    gif = make_gif(folder / "g.gif", seconds=2)
    fixed_rate(gif, folder / "g.mp4", "80:64")
    broken = make_gif(folder / "b.gif", seconds=2)
    (folder / "b.mp4").write_bytes(b"broken")
    assert main(["gif", str(folder), "--convert", "--min-size", "0.001"]) == 0
    capsys.readouterr()
    rows = GifRecords(str(folder)).all()
    assert rows["g.gif"]["video"] == "g~2.mp4" and rows["b.gif"]["reason"] == GifCommand.HOW["replaced"]
    assert (folder / "g~2.mp4").is_file() and broken.exists()
