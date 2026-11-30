"""1.21.1: ``gif --convert`` follows the signal contract of ``shrink`` and reports a resumed run."""
import os
import signal
import threading
import time
from pathlib import Path

import pytest

from mediatools.cli import main
from mediatools.gifs import GifConverter, GifRecords


class FakeConverter:
    """Stand-in for GifConverter: writes a small video, can send signals to its own process."""

    LABEL = "fake"
    script: list[str] = []          # per call: "ok", "int" (one Ctrl+C), "abort" (two Ctrl+C)

    def __init__(self) -> None:
        """Start without abort."""
        self.aborted = False

    def abort(self) -> None:
        """Remember the abort."""
        self.aborted = True

    def convert(self, _gif: str, target: str, _on_progress: object = None) -> tuple[bool, str]:
        """Act as the script says.

        Args:
            target: Video path.

        Returns:
            Result like GifConverter.convert.
        """
        step = self.script.pop(0) if self.script else "ok"
        if step in ("int", "abort"):
            os.kill(os.getpid(), signal.SIGINT)
            time.sleep(0.5)                         # the main thread handles the signal
        if step == "abort":
            os.kill(os.getpid(), signal.SIGINT)
            for _ in range(50):
                if self.aborted:
                    return False, "interrupted: stopped by the user"
                time.sleep(0.1)
            return False, "failed: abort never arrived"
        Path(target).write_bytes(b"v" * 1000)
        return True, ""


@pytest.fixture(name="fake")
def fixture_fake(monkeypatch: pytest.MonkeyPatch) -> type[FakeConverter]:
    """Use the fake converter and no sleep lock.

    Args:
        monkeypatch: Attribute patching (fixture).

    Returns:
        The fake class (its ``script`` drives the calls).
    """
    FakeConverter.script = []
    monkeypatch.setattr("mediatools.gifs.command.GifConverter", FakeConverter)

    class NoLock:
        """Sleep lock that does nothing."""

        def __init__(self, *_args) -> None:
            """Accept any arguments."""

        def start(self) -> bool:
            """Pretend to lock.

            Returns:
                True.
            """
            return True

        def stop(self) -> None:
            """Pretend to unlock."""

    monkeypatch.setattr("mediatools.gifs.command.SleepInhibitor", NoLock)
    return FakeConverter


def gifs(folder: Path, count: int) -> list[Path]:
    """Create GIF-named files of different sizes above 1 MB.

    Args:
        folder: Target folder.
        count: Number of files.

    Returns:
        Paths, largest first.
    """
    folder.mkdir(parents=True, exist_ok=True)
    paths = []
    for index in range(count):
        path = folder / f"g{index}.gif"
        path.write_bytes(b"G" * (3_000_000 - index * 100_000))
        paths.append(path)
    return paths


def output(capsys: pytest.CaptureFixture) -> str:
    """Return what the command printed.

    Args:
        capsys: Output capture.

    Returns:
        Standard output and error.
    """
    captured = capsys.readouterr()
    return captured.out + captured.err


def test_first_ctrl_c_stops_after_the_running_gif(tmp_path: Path, fake: type[FakeConverter],
                                                  capsys: pytest.CaptureFixture) -> None:
    """One Ctrl+C: the running GIF is finished, no new one starts, the next run continues.

    Args:
        tmp_path: Temporary directory (fixture).
        fake: Fake converter class (fixture).
        capsys: Output capture (fixture).
    """
    files = gifs(tmp_path / "c", 3)
    before = signal.getsignal(signal.SIGINT)
    fake.script = ["int"]
    assert main(["gif", str(tmp_path / "c"), "--convert", "--jobs", "1"]) == 130
    out = output(capsys)
    assert "stopping after the running GIF(s)" in out and "2 GIF file(s) left" in out
    assert "done g0.gif" in out
    assert [p.name for p in files if Path(GifRecords.video_name(str(p))).exists()] == ["g0.gif"]
    assert signal.getsignal(signal.SIGINT) is before                              # handler restored
    assert main(["gif", str(tmp_path / "c"), "--convert", "--jobs", "1"]) == 0
    out = output(capsys)
    assert "resuming: 1 GIF file(s)" in out and "converting 2 GIF(s)" in out


def test_second_ctrl_c_aborts_without_recording(tmp_path: Path, fake: type[FakeConverter],
                                                capsys: pytest.CaptureFixture) -> None:
    """Two Ctrl+C: the running GIF is aborted and not recorded, so it is tried again.

    Args:
        tmp_path: Temporary directory (fixture).
        fake: Fake converter class (fixture).
        capsys: Output capture (fixture).
    """
    gifs(tmp_path / "c", 2)
    fake.script = ["abort"]
    assert main(["gif", str(tmp_path / "c"), "--convert", "--jobs", "1"]) == 130
    out = output(capsys)
    assert "aborting the running GIF(s) now" in out and "interrupted:" in out
    assert not GifRecords(str(tmp_path / "c")).all()
    assert main(["gif", str(tmp_path / "c"), "--convert", "--jobs", "1"]) == 0
    assert "converting 2 GIF(s)" in output(capsys)


def test_retry_failed_and_progress_line(tmp_path: Path, fake: type[FakeConverter],
                                        capsys: pytest.CaptureFixture, monkeypatch: pytest.MonkeyPatch) -> None:
    """Failed GIFs are skipped and named; --retry-failed tries them; progress names the files in work.

    Args:
        tmp_path: Temporary directory (fixture).
        fake: Fake converter class (fixture).
        capsys: Output capture (fixture).
        monkeypatch: Attribute patching (fixture).
    """
    del fake
    folder = tmp_path / "c"
    gif = gifs(folder, 1)[0]
    GifRecords(str(folder)).put(gif.name, size=gif.stat().st_size, status="failed", reason="failed: x")
    assert main(["gif", str(folder), "--convert"]) == 0
    out = output(capsys)
    assert "1 GIF file(s) failed in an earlier run and are skipped" in out and "nothing to convert" in out
    monkeypatch.setattr("mediatools.gifs.command.GifCommand.PROGRESS_SECONDS", 0)
    assert main(["gif", str(folder), "--convert", "--retry-failed"]) == 0
    out = output(capsys)
    assert "converting 1 GIF(s)" in out and "[1/1]" in out
    assert GifRecords(str(folder)).all()[gif.name]["status"] == "converted"


def test_sigterm_aborts_at_once(tmp_path: Path, fake: type[FakeConverter], capsys: pytest.CaptureFixture,
                                monkeypatch: pytest.MonkeyPatch) -> None:
    """SIGTERM aborts like a second Ctrl+C.

    Args:
        tmp_path: Temporary directory (fixture).
        fake: Fake converter class (fixture).
        capsys: Output capture (fixture).
        monkeypatch: Attribute patching (fixture).
    """
    gifs(tmp_path / "c", 2)

    def term(_self: FakeConverter, _gif: str, _target: str) -> tuple[bool, str]:
        """Send SIGTERM to the own process.

        Returns:
            An interrupted result.
        """
        os.kill(os.getpid(), signal.SIGTERM)
        time.sleep(0.5)
        return False, "interrupted: stopped by the user"

    monkeypatch.setattr(fake, "convert", term)
    assert main(["gif", str(tmp_path / "c"), "--convert", "--jobs", "1"]) == 130
    assert "aborting the running GIF(s) now" in output(capsys)


def test_converter_abort_kills_running_process(tmp_path: Path) -> None:
    """abort() ends a running child at once and refuses new ones.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    converter = GifConverter(timeout=60)
    result: list = []
    worker = threading.Thread(target=lambda: result.append(converter._run(["sleep", "30"])))  # pylint: disable=W0212
    worker.start()
    time.sleep(0.5)
    started = time.monotonic()
    converter.abort()
    worker.join(timeout=10)
    assert not worker.is_alive() and time.monotonic() - started < 5
    assert result[0].returncode != 0
    assert converter._run(["true"]).returncode == -9                                      # pylint: disable=W0212
    assert converter.convert(str(tmp_path / "a.gif"), str(tmp_path / "a.mp4"))[1].startswith("interrupted")
