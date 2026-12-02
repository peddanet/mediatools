"""Release 1.30.0: an existing x.mp4 next to a GIF is checked and adopted instead of 'taken'."""
import logging
import os
from pathlib import Path

import pytest

from test_release_1200 import make_gif, needs_svt, output
from mediatools.cli import main
from mediatools.gifs.command import GifCommand
from mediatools.gifs.converter import GifConverter
from mediatools.gifs.origin import OriginFinder
from mediatools.gifs.records import GifRecords

LOG = logging.getLogger("t")
OLD_TAKEN = "taken: a file with the video's name exists already"


class Probe(GifConverter):
    """GifConverter with fixed answers of ffprobe and of the refusal check."""

    def __init__(self, frames: tuple[int, int] = (10, 10), sizes: tuple = ((97, 65), (98, 66)),
                 refusal: str = "") -> None:
        """Remember the answers.

        Args:
            frames: Decoded frames of GIF and video.
            sizes: Dimensions of GIF and video.
            refusal: Answer of :meth:`refusal`.
        """
        super().__init__()
        self.answers = {"frames": list(frames), "sizes": list(sizes), "refusal": refusal}

    def refusal(self, gif: str) -> str:
        """Return the fixed refusal.

        Args:
            gif: Ignored.

        Returns:
            The refusal.
        """
        del gif
        return self.answers["refusal"]

    def decoded_frames(self, path: str) -> int:
        """Return the next fixed frame count.

        Args:
            path: Ignored.

        Returns:
            GIF first, then video.
        """
        del path
        return self.answers["frames"].pop(0)

    def dimensions(self, path: str) -> tuple[int, int]:
        """Return the dimensions of GIF or video.

        Args:
            path: ``.gif`` or not.

        Returns:
            The fixed size.
        """
        return self.answers["sizes"][0 if path.endswith(".gif") else 1]


def pair(tmp_path: Path, gif_size: int = 100, video_size: int = 10) -> tuple[str, str]:
    """Write a GIF and a video of given sizes.

    Args:
        tmp_path: Folder.
        gif_size: Bytes of the GIF.
        video_size: Bytes of the video.

    Returns:
        Their paths.
    """
    (tmp_path / "x.gif").write_bytes(b"g" * gif_size)
    (tmp_path / "x.mp4").write_bytes(b"v" * video_size)
    return str(tmp_path / "x.gif"), str(tmp_path / "x.mp4")


def test_adopt_reasons(tmp_path: Path) -> None:
    """Every check of an existing video has its reason; padded dimensions are fine.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    gif, video = pair(tmp_path)
    seen: list = []
    assert Probe().adopt(gif, video, seen.append) == "" and seen == [0.1, 0.5, 0.9]
    assert Probe(sizes=((98, 66), (98, 66))).adopt(gif, video) == ""
    assert Probe(refusal="transparent: no").adopt(gif, video) == "transparent: no"
    assert Probe(frames=(10, 0)).adopt(gif, video).endswith("the existing x.mp4 does not decode")
    assert Probe(frames=(10, 9)).adopt(gif, video).endswith("has 9 frame(s), the GIF 10")
    assert Probe(sizes=((97, 65), (200, 100))).adopt(gif, video).endswith("is 200x100 pixels, the GIF 97x65")
    big_gif, big_video = pair(tmp_path, 10, 10)
    assert Probe().adopt(big_gif, big_video).endswith("not smaller than the GIF")
    stopped = Probe()
    stopped.abort()
    assert stopped.adopt(gif, video) == "interrupted: stopped by the user"
    for reason in (Probe(frames=(1, 2)).adopt(gif, video), Probe(frames=(1, 0)).adopt(gif, video)):
        assert reason.startswith(GifConverter.CHECKED) and reason.split(":", 1)[0] == "taken"


def item_of(*paths: Path, row: dict | None = None) -> dict:
    """Build a scan item.

    Args:
        *paths: Names of the GIF file.
        row: Deciding row.

    Returns:
        The item.
    """
    return {"path": str(paths[0]), "size": os.path.getsize(paths[0]), "kind": OriginFinder.PLAIN, "row": row,
            "names": [{"path": str(p), "kind": OriginFinder.PLAIN, "row": row} for p in paths]}


def test_existing_video(tmp_path: Path) -> None:
    """One regular x.mp4 is a candidate; links, different files and the GIF itself are not.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    gif = tmp_path / "a.gif"
    gif.write_bytes(b"g" * 50)
    other = tmp_path / "b.gif"
    os.link(gif, other)
    assert GifCommand.existing_video(item_of(gif, other)) == ("", "")    # type: ignore[arg-type]
    (tmp_path / "b.mp4").write_bytes(b"v")
    assert GifCommand.existing_video(item_of(gif, other)) == (str(tmp_path / "b.mp4"), "")  # type: ignore
    os.link(tmp_path / "b.mp4", tmp_path / "a.mp4")
    assert GifCommand.existing_video(item_of(gif, other))[0] == str(tmp_path / "a.mp4")  # type: ignore
    os.remove(tmp_path / "a.mp4")
    (tmp_path / "a.mp4").write_bytes(b"w")
    assert "different files" in GifCommand.existing_video(item_of(gif, other))[1]  # type: ignore[arg-type]
    os.remove(tmp_path / "a.mp4")
    (tmp_path / "a.mp4").symlink_to("b.mp4")
    assert "not a regular file" in GifCommand.existing_video(item_of(gif, other))[1]  # type: ignore[arg-type]
    os.remove(tmp_path / "a.mp4")
    os.remove(tmp_path / "b.mp4")
    os.link(gif, tmp_path / "a.mp4")
    assert "the GIF itself" in GifCommand.existing_video(item_of(gif))[1]  # type: ignore[arg-type]


def test_pending_taken(tmp_path: Path) -> None:
    """An unchecked 'taken' GIF is planned once; a checked one only when its x.mp4 is gone.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    gif = tmp_path / "a.gif"
    gif.write_bytes(b"g" * 50)
    (tmp_path / "a.mp4").write_bytes(b"v")

    def pending(reason: str, size: int = 50, retry: bool = False) -> bool:
        """Ask pending() for a 'taken' row.

        Args:
            reason: Reason of the row.
            size: Recorded size.
            retry: ``retry_failed``.

        Returns:
            Its answer.
        """
        row = {"status": "taken", "size": size, "reason": reason}
        return GifCommand.pending(item_of(gif, row=row), retry)  # type: ignore[arg-type]

    checked = GifConverter.CHECKED + ", the existing x.mp4 has 3 frame(s), the GIF 4"
    assert pending(OLD_TAKEN) and pending("") and not pending(checked)
    assert pending(checked, size=49) and pending(checked, retry=True)
    os.remove(tmp_path / "a.mp4")
    assert pending(checked)


def test_convert_item_adopts(tmp_path: Path) -> None:
    """``gif --convert`` (the alias) adopts too, links further names and records the reason.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    gif = tmp_path / "a.gif"
    gif.write_bytes(b"g" * 100)
    os.link(gif, tmp_path / "b.gif")
    (tmp_path / "b.mp4").write_bytes(b"v" * 5)
    command = GifCommand(str, converter=Probe())
    item = item_of(gif, tmp_path / "b.gif")
    assert command._convert_item(item)[1:] == ("converted", "")              # type: ignore  # pylint: disable=W0212
    assert os.stat(tmp_path / "a.mp4").st_ino == os.stat(tmp_path / "b.mp4").st_ino
    rows = GifRecords(str(tmp_path)).all()
    assert rows["a.gif"]["status"] == "converted" and rows["a.gif"]["reason"] == GifCommand.ADOPTED
    assert rows["b.gif"]["video"] == "b.mp4" and rows["b.gif"]["video_size"] == 5
    (tmp_path / "c.gif").write_bytes(b"g" * 100)
    (tmp_path / "c.mp4").write_bytes(b"w" * 5)
    command = GifCommand(str, converter=Probe(frames=(10, 7)))
    status, reason = command._convert_item(item_of(tmp_path / "c.gif"))[1:]  # type: ignore  # pylint: disable=W0212
    assert status == "taken" and reason.startswith(GifConverter.CHECKED)
    assert (tmp_path / "c.mp4").read_bytes() == b"w" * 5                       # the video is never touched
    (tmp_path / "d.gif").write_bytes(b"g" * 100)
    (tmp_path / "d.mp4").symlink_to("c.mp4")
    assert command._convert_item(item_of(tmp_path / "d.gif"))[1] == "taken"  # type: ignore  # pylint: disable=W0212


@needs_svt
def test_shrink_adopts_lost_conversions_then_accept(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """A conversion whose row was lost is adopted, a foreign x.mp4 stays 'taken'; accept removes the GIF.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    root = tmp_path / "c"
    gif = make_gif(root / "a" / "g.gif", seconds=2)
    other = make_gif(root / "b" / "h.gif", seconds=3)
    args = ["shrink", str(root), "--media", "gif", "--min-size", "1K", "--foreground", "--yes", "--jobs", "1"]
    assert main(args) == 0
    video = (root / "a" / "g.mp4").read_bytes()
    os.replace(root / "b" / "h.mp4", root / "b" / "keep.mp4")
    (root / "b" / "h.mp4").write_bytes(video)                    # a video of another GIF: 20 frames, not 30
    for path in (gif, other):                                    # rows as a run before 1.30.0 left them
        GifRecords(str(path.parent)).put(path.name, size=path.stat().st_size, status="taken", reason=OLD_TAKEN)
    capsys.readouterr()
    assert main(args) == 0
    out = output(capsys)
    assert "converted: 1 (of them 1 existing x.mp4 adopted)" in out
    assert "(existing x.mp4 not this GIF's video): 1" in out
    row = GifRecords(str(gif.parent)).all()["g.gif"]
    assert row["status"] == "converted" and row["reason"] == GifCommand.ADOPTED
    row = GifRecords(str(other.parent)).all()["h.gif"]
    assert row["status"] == "taken" and row["reason"].endswith("frame(s), the GIF 30")
    assert main(args) == 0 and "converted: 0 (of them 0" in output(capsys)   # the checked one is not tried again
    assert main(["shrink", str(root), "--media", "gif", "--accept", "--yes"]) == 0
    assert not gif.exists() and (root / "a" / "g.mp4").read_bytes() == video
    assert other.exists() and (root / "b" / "h.mp4").read_bytes() == video and LOG


def test_folder_chooser_cancel_gives_empty_text(monkeypatch: pytest.MonkeyPatch) -> None:
    """Tk may answer Cancel of the folder chooser with an empty tuple: the settings get ''.

    Args:
        monkeypatch: Patcher (fixture).
    """
    from tkinter import filedialog                       # pylint: disable=import-outside-toplevel
    from mediatools.gui.settingsdialog import SettingsHooks  # pylint: disable=import-outside-toplevel
    monkeypatch.setattr(filedialog, "askdirectory", lambda **_kw: ())
    assert SettingsHooks().choose_folder("/start") == ""
    monkeypatch.setattr(filedialog, "askdirectory", lambda **kw: kw["initialdir"] + "/x")
    assert SettingsHooks().choose_folder("/start") == "/start/x"
