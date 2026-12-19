"""Shared fixtures: isolated data directory, generated media, fake player.

The tests never touch the real desktop or session (dev-conventions,
handover v8): :func:`pytest_configure` gives the whole run its own runtime
folder and a Wayland display name that does not exist, and keeps the X
display only when ``tools/check.sh`` started the run on its virtual display
(``MEDIATOOLS_XVFB=1``, Xvfb). Git in the tests reads neither the user's
nor the system's configuration (since 1.30.0: a global ``tag.gpgsign`` or
``commit.gpgsign`` made every test tag fail without a terminal). Every test gets its own data folders
(:func:`datadir`). Waits for child processes have a time limit
(:data:`CHILD_TIMEOUT`).
"""
import gc
import os
import shutil
import stat
import subprocess
import sys
import tempfile
from collections.abc import Iterator
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))
pytest_plugins = ["pytest_progress", "bundle_tests"]   # bundle: progress bar, skip tests of unchanged bundle files

CHILD_TIMEOUT = 300           # seconds; a child that takes longer is killed, the test fails
VIRTUAL_DISPLAY_HINT = "the Tk tests need the virtual display of tools/check.sh (Xvfb)"


def pytest_configure(config: pytest.Config) -> None:
    """Keep the whole test run away from the real desktop session.

    Args:
        config: pytest configuration (unused).
    """
    del config
    os.environ["WAYLAND_DISPLAY"] = "mediatools-test-no-display"
    os.environ["XDG_RUNTIME_DIR"] = tempfile.mkdtemp(prefix="mediatools-test-run-")
    if os.environ.get("MEDIATOOLS_XVFB") != "1":
        os.environ.pop("DISPLAY", None)
    os.environ["GIT_CONFIG_GLOBAL"] = os.devnull       # git-config(1): replaces ~/.gitconfig for the run
    os.environ["GIT_CONFIG_NOSYSTEM"] = "1"            # and skips /etc/gitconfig


HAVE_FFMPEG = shutil.which("ffmpeg") is not None and shutil.which("ffprobe") is not None
HAVE_RSYNC = shutil.which("rsync") is not None
needs_ffmpeg = pytest.mark.skipif(not HAVE_FFMPEG, reason="ffmpeg/ffprobe not installed")
needs_rsync = pytest.mark.skipif(not HAVE_RSYNC, reason="rsync not installed")


@pytest.fixture(autouse=True)
def collect_in_main_thread() -> Iterator[None]:
    """Detach Tk variables left over by a test, in the main thread.

    A variable with a trace callback stays alive after its window is
    destroyed: the Tcl interpreter holds the callback, which holds the form,
    which holds the variable. When such a variable is finalised later, the
    garbage collector may run in a worker thread (e.g. of a parallel shrink
    test), where Tk refuses with "main thread is not in main loop". Cutting
    the link to the interpreter here makes the finaliser a no-op. Only the
    tests share one process between Tk and threads; the program runs the
    GUI and a shrink in separate processes.

    Yields:
        Nothing.
    """
    yield
    gc.collect()
    tkinter = sys.modules.get("tkinter")
    if tkinter is not None:
        for item in gc.get_objects():
            if isinstance(item, tkinter.Variable):
                item._tk = None              # pylint: disable=protected-access


@pytest.fixture(autouse=True)
def datadir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Give every test its own temporary ``MEDIATOOLS_HOME`` and XDG folders.

    Args:
        tmp_path: Per-test temporary directory (pytest fixture).
        monkeypatch: Environment patcher (pytest fixture).

    Returns:
        Path of the data directory.
    """
    home = tmp_path / "mediatools_home"
    monkeypatch.setenv("MEDIATOOLS_HOME", str(home))
    for name in ("XDG_DATA_HOME", "XDG_CONFIG_HOME", "XDG_STATE_HOME", "XDG_CACHE_HOME"):
        monkeypatch.setenv(name, str(tmp_path / "xdg" / name.lower()))
    return home


def make_video(path: Path, seconds: int = 2, codec: str = "libx264") -> str:
    """Create a small test video with ffmpeg.

    Args:
        path: Output file.
        seconds: Duration in seconds.
        codec: ffmpeg video encoder, e.g. ``libx264`` or ``libx265``.

    Returns:
        The path as string.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-f", "lavfi",
           "-i", f"testsrc=duration={seconds}:size=160x120:rate=10", "-c:v", codec]
    if codec == "libx265":
        cmd += ["-x265-params", "log-level=error"]
    subprocess.run(cmd + [str(path)], check=True, timeout=CHILD_TIMEOUT)
    return str(path)


def make_file(path: Path, content: bytes = b"x") -> str:
    """Create a small file.

    Args:
        path: File to create (parents are created).
        content: Bytes to write.

    Returns:
        The path as string.
    """
    os.makedirs(os.path.dirname(path), exist_ok=True)
    Path(path).write_bytes(content)
    return str(path)


def read(path: str) -> bytes:
    """Read a file completely.

    Args:
        path: File to read.

    Returns:
        Its content as bytes.
    """
    return Path(path).read_bytes()


@pytest.fixture
def fake_player(tmp_path: Path) -> str:
    """Provide a stand-in GUI player.

    The script stays alive like a player window; SIGUSR1 simulates the user
    closing the window (exit code 0).

    Args:
        tmp_path: Per-test temporary directory (pytest fixture).

    Returns:
        Path of the executable script.
    """
    script = tmp_path / "fakeplayer"
    script.write_text("#!/bin/bash\n"
                      "trap 'kill $c 2>/dev/null; exit 0' USR1\n"
                      "trap 'kill $c 2>/dev/null; exit 143' TERM\n"
                      "sleep 600 & c=$!\nwait $c\n")
    script.chmod(script.stat().st_mode | stat.S_IEXEC)
    return str(script)
