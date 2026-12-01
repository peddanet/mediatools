"""Release 1.28.4: review decides like accept; reject searches the job; kept GIFs named."""
import logging
import os
import tkinter as tk
from pathlib import Path

import pytest

from test_gui_tk import fixture_root  # noqa: F401  pylint: disable=unused-import
from test_release_1280 import LOG, collection, converted, status
from test_release_1281 import FakeConsole
from mediatools.cli import Cli
from mediatools.core.config import Config
from mediatools.core.prompt import Prompt
from mediatools.gifs.command import GifCommand
from mediatools.gifs.records import GifRecords
from mediatools.gifs.rejecter import GifRejecter
from mediatools.gifs.reviewjobs import JobResults, ReviewJobs
from mediatools.gifs.reviewlist import ReviewList
from mediatools.gui.reviewpanel import ReviewPanel
from mediatools.shrink.jobregistry import JobEntry
from mediatools.shrink.jobspec import JobSpec


def half_rejected(pics: Path) -> tuple[Path, Path]:
    """A GIF with two names: one rejected (its .mp4 gone), one still converted.

    Args:
        pics: Job folder.

    Returns:
        The converted name and the rejected name.
    """
    keep = converted(pics / "a", "x.gif")
    other = pics / "b" / "x.gif"
    other.parent.mkdir(parents=True)
    os.link(keep, other)
    GifRecords(str(other.parent)).put("x.gif", size=11, sha256=GifRecords.sha256(str(other)),
                                      video="x.mp4", video_size=5, status="rejected")
    return keep, other


def test_review_lists_a_partly_rejected_gif_as_rejected(root: tk.Tk, tmp_path: Path) -> None:
    """A name of the same data is rejected: listed, not waiting, not counted; Reject finishes it.

    Args:
        root: Main window (fixture).
        tmp_path: Temporary directory (fixture).
    """
    pics = tmp_path / "pics"
    keep, _other = half_rejected(pics)
    converted(pics / "c", "y.gif", b"GIF89a-other", b"vid")
    folders = ReviewList(str(pics), Config().db_name()).load()
    flags = {os.path.basename(f.path): [(i.rejected, i.key != (0, 0)) for i in f.files] for f in folders}
    assert flags == {"a": [(True, True)], "c": [(False, True)]}
    item = JobResults(JobEntry(JobSpec(str(pics)), {"media": "gif"}), folders)
    assert item.waiting == 1 and item.reviewable and ReviewJobs.total([item]) == 1
    only = JobResults(JobEntry(JobSpec(str(pics)), {"media": "gif"}), folders[:1])
    assert only.waiting == 0 and only.reviewable
    console = FakeConsole()
    panel = ReviewPanel(root, console=console)  # type: ignore[arg-type]
    panel.results = {"k": item}
    panel.chosen = "k"
    assert panel.show(folders) == 1
    assert panel.tree.set("f:" + str(keep), "accept") == ReviewPanel.REJECTED
    assert panel.tree.set("d:" + str(pics / "a"), "gifs") == "0"
    assert "1 rejected only in part - select them and press Reject" in panel.message.get()
    panel.tree.selection_set("f:" + str(keep))
    assert panel.reject()
    assert console.runs == [["shrink", str(pics), "--media", "gif", "--reject", str(keep)]]


def test_reject_finishes_a_partial_reject(tmp_path: Path) -> None:
    """The names still converted lose their .mp4 and become rejected; the GIF stays.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    pics = tmp_path / "pics"
    keep, other = half_rejected(pics)
    assert GifRejecter(GifCommand(str), LOG).reject(str(pics), [str(keep)], Prompt(assume_yes=True)) == 0
    assert status(keep) == "rejected" and status(other) == "rejected"
    assert keep.exists() and not (keep.parent / "x.mp4").exists()


def test_reject_refuses_a_gif_outside_the_tree(tmp_path: Path) -> None:
    """A GIF outside the searched tree stops the reject loudly; nothing changes.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    root = collection(tmp_path)
    gif = converted(tmp_path / "elsewhere", "x.gif")
    assert GifRejecter(GifCommand(str), LOG).reject(str(root), [str(gif)], Prompt(assume_yes=True)) == 2
    assert status(gif) == "converted" and (gif.parent / "x.mp4").exists()


def test_cli_reject_with_the_job_folder(tmp_path: Path) -> None:
    """``shrink JOB --media gif --reject GIF`` finds names outside [collection] root.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    pics = tmp_path / "pics"
    inside = pics / "deep" / "coll"
    inside.mkdir(parents=True)
    Config().set_value("collection", "root", str(inside))
    gif = converted(inside / "a", "x.gif")
    other = pics / "outer" / "x.gif"
    other.parent.mkdir(parents=True)
    os.link(gif, other)
    os.link(gif.parent / "x.mp4", other.parent / "x.mp4")
    GifRecords(str(other.parent)).put("x.gif", size=11, video="x.mp4", video_size=5, status="converted")
    assert GifRejecter(GifCommand(str), LOG).reject(str(pics), [str(gif)], Prompt(assume_yes=True)) == 0
    assert status(other) == "rejected" and not (other.parent / "x.mp4").exists()
    assert Cli().parser.parse_args(["shrink", str(pics), "--media", "gif", "--reject", str(gif)]).path == str(pics)


def test_accept_names_kept_gifs(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A further name whose .mp4 name is taken: since 1.28.5 replaced as <name>.mp4, the GIF goes.

    Args:
        tmp_path: Temporary directory (fixture).
        caplog: Log capture (fixture).
    """
    root = collection(tmp_path)
    gif = converted(root / "a", "x.gif")
    (root / "b").mkdir()
    os.link(gif, root / "b" / "x.webp")
    (root / "b" / "x.mp4").write_bytes(b"another file")
    log = logging.getLogger("t")
    with caplog.at_level(logging.INFO):
        command = GifCommand(str)
        assert command.commit(str(root), command.scan(str(root), 0, log), log, Prompt(assume_yes=True)) == 0
    text = "\n".join(caplog.messages)
    assert "1 of these further names get the name '<name>.mp4'" in text
    assert "RESULT: 1 of 1 GIF file(s) accepted" in text and "(1 of them as <name>.mp4)" in text
    assert not gif.exists() and status(gif) == "committed"
    assert (root / "b" / "x.mp4").read_bytes() == b"another file" and (root / "b" / "x.webp.mp4").exists()
