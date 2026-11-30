"""Release 1.24.0: a GIF reports its progress while it is checked and encoded."""
from pathlib import Path

from test_release_1200 import needs_svt
from test_shrink_gif import make_gif
from mediatools.gifs.converter import GifConverter
from mediatools.gifs.shrinker import GifEncoder

FAKE_FFMPEG = """#!/bin/sh
for n in 0 0 3 6 9 10; do echo "frame=$n"; echo "progress=continue"; done
echo "an error line" >&2
exit 0
"""


def test_frames_written_become_the_share(tmp_path: Path) -> None:
    """Every ``frame=N`` line of ffmpeg becomes N / frames expected; stderr is kept.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    fake = tmp_path / "ffmpeg"
    fake.write_text(FAKE_FFMPEG, encoding="utf-8")
    fake.chmod(0o755)
    shares: list[float] = []
    result = GifConverter()._run_progress([str(fake)], 10, shares.append)  # pylint: disable=protected-access
    assert shares == [0.0, 0.0, 0.3, 0.6, 0.9, 1.0]
    assert result.returncode == 0 and "an error line" in result.stderr


@needs_svt
def test_gif_progress_ends_at_full(tmp_path: Path) -> None:
    """A real encode reports 5 % first, 100 % last and never goes backwards.

    How many values come in between depends on the machine: SVT-AV1 holds
    frames back before it writes any, so a fast or busy run may report only
    the start and the end of the encode.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    gif = make_gif(tmp_path / "a.gif")
    shares: list[float] = []
    assert GifEncoder(GifConverter()).encode(str(gif), str(tmp_path / "a.mp4"), shares.append)
    assert shares[0] == 0.05 and shares[-1] == 1.0 and shares == sorted(shares)
    assert 0.8 in shares and 0.9 in shares


def test_refused_gif_and_no_callback(tmp_path: Path) -> None:
    """A refused GIF reports nothing before its end; convert works without a callback.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    converter = GifConverter()
    converter.dimensions = lambda _path: (32, 32)  # type: ignore[method-assign]
    shares: list[float] = []
    ok, reason = converter.convert(str(tmp_path / "x.gif"), str(tmp_path / "x.mp4"), shares.append)
    assert not ok and reason.startswith("small") and not shares
    assert converter.convert(str(tmp_path / "x.gif"), str(tmp_path / "x.mp4"))[1].startswith("small")


def test_progress_run_has_a_time_limit(tmp_path: Path) -> None:
    """An ffmpeg that hangs is killed after the time limit; the conversion fails.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    fake = tmp_path / "ffmpeg"
    fake.write_text("#!/bin/sh\nexec sleep 30\n", encoding="utf-8")
    fake.chmod(0o755)
    converter = GifConverter(ffmpeg=str(fake), timeout=1)
    converter.refusal = lambda _gif: ""  # type: ignore[method-assign]
    converter.packets = lambda _path: 10  # type: ignore[method-assign]
    ok, reason = converter.convert(str(tmp_path / "x.gif"), str(tmp_path / "x.mp4"))
    assert not ok and reason == "failed: ffmpeg took longer than 1 s"
