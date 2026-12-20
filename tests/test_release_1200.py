"""1.20.0: ``mediatools gif`` turns animated GIFs into AV1 videos and removes the GIFs."""
import logging
import os
import sqlite3
import subprocess  # nosec B404 - test helper runs ffmpeg with an argument list
from pathlib import Path

import pytest

from conftest import HAVE_FFMPEG
from mediatools.cli import main
from mediatools.core.prompt import Prompt
from mediatools.core.runcontrol import RunControl
from mediatools.gifs import GifCommitter, GifConverter, GifRecords, OriginFinder
from mediatools.shrink.database import ShrinkDatabase as Database

LOG = logging.getLogger("test")
LOCKS: list[str] = []


class FakeInhibitor:
    """Stand-in for SleepInhibitor: tests never take a real sleep lock."""

    def __init__(self, why: str, _log: logging.Logger) -> None:
        """Remember the reason.

        Args:
            why: Reason of the lock.
            _log: Logger (unused).
        """
        self.why = why

    def start(self) -> bool:
        """Record the start.

        Returns:
            True.
        """
        LOCKS.append(f"start {self.why}")
        return True

    def stop(self) -> None:
        """Record the end."""
        LOCKS.append(f"stop {self.why}")


@pytest.fixture(autouse=True)
def no_sleep_lock(monkeypatch: pytest.MonkeyPatch) -> None:
    """Replace the sleep lock of the gif command.

    Args:
        monkeypatch: Attribute patching (fixture).
    """
    LOCKS.clear()
    monkeypatch.setattr("mediatools.gifs.command.SleepInhibitor", FakeInhibitor)


def _svt() -> bool:
    """Tell whether ffmpeg has the SVT-AV1 encoder."""
    if not HAVE_FFMPEG:
        return False
    out = subprocess.run(["ffmpeg", "-hide_banner", "-encoders"], capture_output=True, text=True,  # nosec
                         check=False, timeout=60).stdout
    return "libsvtav1" in out


needs_svt = pytest.mark.skipif(not _svt(), reason="ffmpeg without libsvtav1")


def make_gif(path: Path, seconds: float = 2.0, transparent: bool = False) -> Path:
    """Write a small animated GIF with dithered colours (compresses well as video).

    Args:
        path: Target.
        seconds: Length.
        transparent: Give it transparent pixels.

    Returns:
        The path.
    """
    path.parent.mkdir(parents=True, exist_ok=True)
    if transparent:
        source = ["-f", "lavfi", "-i", f"color=c=red@0.0:s=96x64:r=10:d={seconds},format=rgba,"
                  "drawbox=x=10:y=10:w=30:h=30:color=blue@1:t=fill"]
        graph = "split[a][b];[a]palettegen=reserve_transparent=1[p];[b][p]paletteuse=alpha_threshold=128"
    else:
        source = ["-f", "lavfi", "-i", f"testsrc2=s=97x65:r=10:d={seconds}"]
        graph = "split[a][b];[a]palettegen[p];[b][p]paletteuse=dither=floyd_steinberg"
    subprocess.run(["ffmpeg", "-v", "error", "-y", *source, "-vf", graph, str(path)],  # nosec B603 B607
                   check=True, timeout=120)
    return path


def output(capsys: pytest.CaptureFixture) -> str:
    """Return what the command printed.

    Args:
        capsys: Output capture.

    Returns:
        Standard output and error.
    """
    captured = capsys.readouterr()
    return captured.out + captured.err


def medias_db(folder: Path) -> None:
    """Create a database that looks like the downloader's with a medias table.

    Args:
        folder: Folder that gets ``Metadata/user_data.db``.
    """
    (folder / "Metadata").mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(folder / "Metadata/user_data.db")
    conn.execute("CREATE TABLE medias (id integer, directory text, filename text, size integer, downloaded integer)")
    conn.commit()
    conn.close()


def campaign_db(folder: Path) -> None:
    """Create a database that looks like the downloader's with campaign tables.

    Args:
        folder: Folder that gets ``.downloader/db.sqlite``.
    """
    (folder / ".downloader").mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(folder / ".downloader/db.sqlite")
    conn.execute("CREATE TABLE campaign (id integer)")
    conn.execute("CREATE TABLE post_tier (id integer)")
    conn.commit()
    conn.close()


def test_origin_finder(tmp_path: Path) -> None:
    """The nearest downloader database decides; files that are no database are ignored.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    medias_db(tmp_path / "dl1/unit")
    campaign_db(tmp_path / "dl2/unitaign")
    (tmp_path / "dl1/unit/Posts/Free").mkdir(parents=True)
    (tmp_path / "dl2/unitaign/posts/1").mkdir(parents=True)
    (tmp_path / "own/sub").mkdir(parents=True)
    (tmp_path / "own/notes.db").write_text("not sqlite", encoding="utf-8")
    sqlite3.connect(tmp_path / "own/other.sqlite").close()
    finder = OriginFinder(str(tmp_path))
    assert finder.kind(str(tmp_path / "dl1/unit/Posts/Free")) == OriginFinder.MEDIAS
    assert finder.kind(str(tmp_path / "dl1/unit/Posts")) == OriginFinder.MEDIAS          # cached chain
    assert finder.kind(str(tmp_path / "dl2/unitaign/posts/1")) == OriginFinder.CAMPAIGN
    assert finder.kind(str(tmp_path / "own/sub")) == OriginFinder.PLAIN
    assert finder.kind(str(tmp_path)) == OriginFinder.PLAIN
    assert OriginFinder.classify(str(tmp_path / "missing.db")) is None
    broken = tmp_path / "broken.db"
    broken.write_bytes(b"SQLite format 3\x00" + b"\x00" * 50)
    assert OriginFinder.classify(str(broken)) is None


def test_records_and_rebuild_keeps_gifs(tmp_path: Path) -> None:
    """Rows survive a rebuild of a shared shrink database.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    first, second = tmp_path / "a", tmp_path / "b"
    first.mkdir()
    second.mkdir()
    records = GifRecords(str(first))
    assert not records.all()
    records.put("x.gif", size=5, sha256="s", video="x.mp4", video_size=1, status="converted")
    records.set_status("x.gif", "committed")
    assert records.all()["x.gif"]["status"] == "committed"
    os.link(first / Database.NAME, second / Database.NAME)          # shared by two folders
    Database(str(first)).own()
    assert GifRecords(str(first)).all()["x.gif"]["video"] == "x.mp4"
    assert GifRecords.video_name("a.b.GIF") == "a.b.mp4"
    plain = tmp_path / "c"
    plain.mkdir()
    Database(str(plain)).ensure()
    assert not GifRecords(str(plain)).all()                          # database without the table


@needs_svt
def test_converter_checks(tmp_path: Path) -> None:
    """A good GIF converts; transparency, failures and larger results are refused.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    converter = GifConverter()
    gif = make_gif(tmp_path / "a.gif")
    assert converter.convert(str(gif), str(tmp_path / "a.mp4")) == (True, "")
    assert converter.decoded_frames(str(tmp_path / "a.mp4")) == converter.packets(str(gif)) == 20
    assert not [n for n in os.listdir(tmp_path) if "gifconv" in n]
    clear = make_gif(tmp_path / "t.gif", transparent=True)
    ok, reason = converter.convert(str(clear), str(tmp_path / "t.mp4"))
    assert not ok and reason.startswith("transparent")
    tiny = tmp_path / "tiny.gif"
    subprocess.run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", "testsrc2=s=48x40:r=5:d=1",  # nosec
                    str(tiny)], check=True, timeout=120)
    ok, reason = converter.convert(str(tiny), str(tmp_path / "tiny.mp4"))
    assert not ok and reason.startswith("small: 48x40 pixels")
    bad = tmp_path / "bad.gif"
    bad.write_bytes(b"GIF89a broken")
    ok, reason = converter.convert(str(bad), str(tmp_path / "bad.mp4"))
    assert not ok and reason.startswith("failed")
    assert converter.decoded_frames(str(bad)) == 0 and converter.packets(str(tmp_path / "none.gif")) == 0


@needs_svt
def test_converter_larger_and_frames(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A video that is not smaller or misses frames is not kept.

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Attribute patching (fixture).
    """
    converter = GifConverter()
    gif = make_gif(tmp_path / "a.gif", seconds=1.0)
    real = converter.decoded_frames
    with monkeypatch.context() as patch:          # not monkeypatch.undo(): that also undoes the test folders
        patch.setattr(converter, "decoded_frames", lambda path: 99 if path.endswith(".gif") else real(path))
        ok, reason = converter.convert(str(gif), str(tmp_path / "a.mp4"))
        assert not ok and "decodable frame(s), the GIF 99" in reason
    with monkeypatch.context() as patch:
        patch.setattr(os.path, "getsize", lambda _path: 10)
        ok, reason = converter.convert(str(gif), str(tmp_path / "a.mp4"))
        assert not ok and reason.startswith("larger")
    assert not (tmp_path / "a.mp4").exists()


def test_converter_timeout(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A run over the time limit is a failure, not a crash.

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Attribute patching (fixture).
    """
    converter = GifConverter(timeout=1)
    monkeypatch.setattr(converter, "transparent", lambda _path: False)

    def slow(cmd: list[str]) -> subprocess.CompletedProcess:
        raise subprocess.TimeoutExpired(cmd, 1)

    monkeypatch.setattr(converter, "_run", slow)
    assert converter.convert(str(tmp_path / "a.gif"), str(tmp_path / "a.mp4")) == \
        (False, "failed: ffmpeg took longer than 1 s")


@needs_svt
def test_report_convert_commit(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """The whole flow: report, convert, commit with link, delete and _flat names.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    root = tmp_path / "c"
    plain = make_gif(root / "own/p.gif")
    medias_db(root / "dl1/unit")
    left = make_gif(root / "dl1/unit/Posts/o.gif")
    campaign_db(root / "dl2/unit")
    linked = make_gif(root / "dl2/unit/posts/l.gif")
    clear = make_gif(root / "own/t.gif", transparent=True)
    (root / "own/_flat").mkdir()
    os.link(plain, root / "own/_flat/own_p.gif")
    (root / "copy").mkdir()
    os.link(plain, root / "copy/p2.gif")                                  # a second name of the same file
    (root / "own/small.gif").write_bytes(b"GIF89a")
    args = [str(root), "--min-size", "0"]
    assert main(["gif", *args]) == 0
    out = output(capsys)
    assert "folders of a downloader with a medias table (left alone): 1 GIF file(s)" in out
    assert "folders of a downloader with campaign tables (GIF becomes a link to the video): 1 GIF file(s)" in out
    assert "other folders (GIF is deleted when accepted): 3 GIF file(s)" in out
    assert "1 further name(s) are hard links" in out
    assert "to convert: 4 GIF file(s)" in out and "nothing was changed" in out
    assert not LOCKS                                                      # a report keeps no lock
    assert main(["gif", *args, "--convert", "--jobs", "2"]) == 1          # small.gif fails
    assert LOCKS == ["start mediatools gif", "stop mediatools gif"]     # released after the run
    out = output(capsys)
    assert "converted 2" in out and "transparent 1" in out and "failed 1" in out
    assert (root / "own/p.mp4").exists() and (root / "dl2/unit/posts/l.mp4").exists()
    assert os.stat(root / "copy/p2.mp4").st_ino == os.stat(root / "own/p.mp4").st_ino     # encoded once
    assert not (root / "dl1/unit/Posts/o.mp4").exists() and not (root / "own/t.mp4").exists()
    assert main(["gif", *args, "--convert"]) == 0                         # nothing pending
    assert "nothing to convert" in output(capsys)
    assert main(["gif", *args, "--commit", "--yes"]) == 0
    out = output(capsys)
    assert "plan: 2 GIF file(s)" in out and "3 name(s): 2 deleted, 1 replaced by a link" in out
    assert "1 further name(s)" in out
    assert "RESULT: 2 of 2 GIF file(s) accepted" in out and "2 name(s) deleted, 1 replaced by a link" in out
    assert not plain.exists() and not (root / "copy/p2.gif").exists() and left.exists() and clear.exists()
    assert GifRecords(str(root / "copy")).all()["p2.gif"]["status"] == "committed"
    assert os.readlink(linked) == "l.mp4" and linked.resolve() == root / "dl2/unit/posts/l.mp4"
    assert not (root / "own/_flat/own_p.gif").exists()
    assert os.stat(root / "own/_flat/own_p.mp4").st_ino == os.stat(root / "own/p.mp4").st_ino
    assert GifRecords(str(root / "own")).all()["p.gif"]["status"] == "committed"
    assert main(["gif", *args, "--commit", "--yes"]) == 0
    assert "nothing to accept" in output(capsys)


@needs_svt
def test_downloaded_again_goes_with_next_commit(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """A removed GIF that comes back unchanged is not converted twice.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    root = tmp_path / "c"
    gif = make_gif(root / "p.gif")
    data = gif.read_bytes()
    args = [str(root), "--min-size", "0"]
    assert main(["gif", *args, "--convert"]) == 0
    assert main(["gif", *args, "--commit", "--yes"]) == 0
    gif.write_bytes(data)                                                 # a downloader fetched it again
    capsys.readouterr()
    assert main(["gif", *args]) == 0
    out = output(capsys)
    assert "1 GIF(s) were downloaded again after --commit" in out and "to convert: 0 GIF file(s)" in out
    assert main(["gif", *args, "--commit", "--yes"]) == 0
    assert "1 name(s) deleted" in output(capsys) and not gif.exists()
    gif.write_bytes(data + b"changed")                                    # a different file: new
    assert main(["gif", *args]) == 0
    assert "to convert: 1 GIF file(s)" in output(capsys)


def test_commit_skips_changed_and_taken(tmp_path: Path) -> None:
    """A changed or vanished GIF stays; a further name with a taken .mp4 name gets <name>.mp4 (1.28.5).

    Args:
        tmp_path: Temporary directory (fixture).
    """
    folder = tmp_path / "d"
    folder.mkdir()
    gif, video = folder / "a.gif", folder / "a.mp4"
    gif.write_bytes(b"g" * 100)
    video.write_bytes(b"v" * 10)
    other = folder / "b.gif"
    os.link(gif, other)
    (folder / "b.mp4").write_bytes(b"other")
    committer = GifCommitter(LOG)

    def step(**change) -> dict:
        """Build a step for a.gif.

        Args:
            **change: Keys to replace.

        Returns:
            The step.
        """
        base = {"names": [{"gif": str(gif), "video": str(video), "kind": OriginFinder.PLAIN}], "size": 100,
                "sha256": GifRecords.sha256(str(gif)), "others": []}
        base.update(change)
        return base

    planned = step()
    committer.other_names(str(folder), [planned])                         # type: ignore[list-item]
    assert planned["others"] == [str(other)]
    done: list = []
    result = committer.apply([planned], GifRecords.sha256, done.append)                 # type: ignore
    assert result["relinked"] == result["renamed"] == 1 and len(done) == 1 and not gif.exists()
    assert os.stat(folder / "b.gif.mp4").st_ino == os.stat(video).st_ino
    assert (folder / "b.mp4").read_bytes() == b"other"                    # the other file is untouched
    gif.write_bytes(b"g" * 100)
    done.clear()
    assert committer.apply([step(sha256="0")], GifRecords.sha256, done.append)["skipped"] == 1  # type: ignore
    gone = step(names=[{"gif": str(folder / "missing.gif"), "video": str(video), "kind": OriginFinder.PLAIN}])
    assert committer.apply([gone], GifRecords.sha256, done.append)["skipped"] == 1      # type: ignore
    alien = folder / "c.gif"
    alien.write_bytes(b"g" * 100)                                         # same content, other file
    mixed = step(names=[{"gif": str(gif), "video": str(video), "kind": OriginFinder.PLAIN},
                        {"gif": str(alien), "video": str(video), "kind": OriginFinder.PLAIN}])
    assert committer.apply([mixed], GifRecords.sha256, done.append)["skipped"] == 1     # type: ignore
    other.unlink(missing_ok=True)
    os.link(gif, folder / "s.gif")
    os.link(video, folder / "s.mp4")                                      # .mp4 name already the video
    assert committer.apply([step(others=[str(folder / "s.gif")])], GifRecords.sha256,
                           done.append)["removed"] == 1                   # type: ignore
    assert not gif.exists() and not (folder / "s.gif").exists() and len(done) == 1


def test_options_and_shrink_lock(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                 capsys: pytest.CaptureFixture) -> None:
    """--convert with --commit is refused, so is any change while shrink runs; commit can be declined.

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Attribute patching (fixture).
        capsys: Output capture (fixture).
    """
    (tmp_path / "c").mkdir()
    assert main(["gif", str(tmp_path / "c"), "--convert", "--commit"]) == 2
    assert "one after the other" in output(capsys)
    with monkeypatch.context() as patch:          # not monkeypatch.undo(): that also undoes the test folders
        patch.setattr(RunControl, "active_pid", lambda _self: 4242)
        assert main(["gif", str(tmp_path / "c"), "--convert"]) == 3
        assert "a shrink job is running" in output(capsys)
    folder = tmp_path / "c/x"
    folder.mkdir()
    (folder / "a.gif").write_bytes(b"g" * 2_000_000)
    (folder / "a.mp4").write_bytes(b"v")
    GifRecords(str(folder)).put("a.gif", size=2_000_000, sha256=GifRecords.sha256(str(folder / "a.gif")),
                                video="a.mp4", video_size=1, status="converted")
    monkeypatch.setattr(Prompt, "yes_no", lambda _self, _question, default=False: False)
    assert main(["gif", str(tmp_path / "c"), "--commit"]) == 0
    assert "nothing was changed" in output(capsys) and (folder / "a.gif").exists()


def test_convert_taken_name(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """An existing x.mp4 is overwritten only by a conversion that passed its checks.

    Since 1.32.0 an x.mp4 that does not decode is replaced by the conversion;
    here the GIF does not decode either, so the conversion fails and the
    file stays as it is.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    folder = tmp_path / "c"
    folder.mkdir()
    (folder / "a.gif").write_bytes(b"g" * 2_000_000)
    (folder / "a.mp4").write_bytes(b"mine")
    assert main(["gif", str(folder), "--convert"]) == 1
    assert "failed 1" in output(capsys)
    assert (folder / "a.mp4").read_bytes() == b"mine"
    assert GifRecords(str(folder)).all()["a.gif"]["status"] == "failed"
