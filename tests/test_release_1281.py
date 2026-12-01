"""Release 1.28.1: the review starts from the shrink jobs, each with its own results."""
import os
import time
import tkinter as tk
from pathlib import Path

import pytest

from test_gui_tk import fixture_root  # noqa: F401  pylint: disable=unused-import
from test_release_1280 import converted
from mediatools.cli import Cli
from mediatools.core.config import Config
from mediatools.core.datadir import DataDir
from mediatools.gifs.reviewjobs import JobResults, ReviewJobs
from mediatools.gifs.reviewlist import ReviewList
from mediatools.gui.app import MediaToolsApp
from mediatools.gui.catalog import CommandCatalog
from mediatools.gui.formstore import FormStore
from mediatools.gui.opener import Opener
from mediatools.gui.reviewpanel import ReviewHooks, ReviewPanel
from mediatools.shrink.jobregistry import JobEntry, JobRegistry
from mediatools.shrink.jobspec import JobSpec

GIF = {"media": "gif", "codec": "av1"}


def remember(root: Path, settings: dict, min_size: int = 0, ext: str = ".gif") -> JobSpec:
    """Enter a job into ``<state>/jobs.json``.

    Args:
        root: Root folder of the job.
        settings: Its settings (``media`` ...).
        min_size: Smallest file size.
        ext: Processed extension.

    Returns:
        The job.
    """
    spec = JobSpec(str(root), frozenset({ext}), min_size=min_size)
    ReviewJobs.default_registry().planned(spec, settings, 0, 0)
    return spec


class FakeConsole:
    """Records the commands instead of running them."""

    def __init__(self) -> None:
        """Start empty."""
        self.runs: list[list[str]] = []

    def run(self, args: list[str], shown: str) -> bool:
        """Record a command.

        Args:
            args: Words after the program name.
            shown: Shown command line.

        Returns:
            True.
        """
        assert shown.startswith("mediatools shrink")
        self.runs.append(args)
        return True


def wait(root: tk.Tk, panel: ReviewPanel) -> None:
    """Let the load of the panel finish.

    Args:
        root: Main window.
        panel: The panel.
    """
    end = time.monotonic() + 20
    while panel.loading is not None and time.monotonic() < end:
        root.update()
        time.sleep(0.05)


def test_review_jobs(tmp_path: Path) -> None:
    """Each job gets the GIFs of its own set; video jobs and missing folders have a note.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    big = tmp_path / "pics"
    converted(big / "a", "x.gif", b"GIF89a" + b"x" * 200)
    converted(big / "b", "small.gif")
    remember(big, GIF, min_size=100)
    remember(big / "b", GIF)
    remember(tmp_path / "videos", {"crf": 28}, ext=".mp4")
    remember(tmp_path / "gone", GIF)
    reader = ReviewJobs(Config().db_name())
    items = {os.path.basename(item.entry.spec.root): reader.load(item) for item in reader.jobs()}
    assert items["pics"].waiting == 1 and items["pics"].reviewable          # min size of the job
    assert items["b"].waiting == 1 and items["b"].gif
    assert items["videos"].note == "video job" and not items["videos"].reviewable
    assert items["gone"].note == "folder missing" and items["gone"].waiting == 0
    assert ReviewJobs.total(list(items.values())) == 2
    assert ReviewList(str(big), Config().db_name(), 100).min_size == 100


def test_panel_jobs_and_results(root: tk.Tk, tmp_path: Path) -> None:
    """All jobs listed, grey ones not choosable, the results of the chosen job; commands with its filter.

    Args:
        root: Main window (fixture).
        tmp_path: Temporary directory (fixture).
    """
    counts: list[int] = []
    opened: list[tuple[str, str]] = []

    class Recorder(Opener):
        """Records the program and the path."""

        def open(self, path: str) -> str:
            """Record instead of opening.

            Args:
                path: File.

            Returns:
                Message.
            """
            opened.append((self.label, path))
            return "opened " + path

    def opener(command: str) -> Opener:
        """Build a recording opener.

        Args:
            command: Program of the opener.

        Returns:
            The opener.
        """
        return Recorder("/bin/true", (), command)
    big = tmp_path / "pics"
    first = converted(big, "direct.gif", b"GIF89a" + b"y" * 3000, b"v" * 10)
    second = converted(big / "sub", "x.gif", b"GIF89a" + b"x" * 2000, b"w" * 30)
    small = remember(tmp_path / "pics" / "sub", GIF)
    gif_job = remember(big, GIF, min_size=1000)
    video_job = remember(tmp_path, {"crf": 28}, ext=".mp4")
    Config().set_value("review", "gif_viewer", "myviewer --fast")
    console = FakeConsole()
    panel = ReviewPanel(root, ReviewHooks(counted=counts.append, opener=opener), console)  # type: ignore[arg-type]
    assert not panel.job() and not panel.accept_job() and panel.message.get().startswith("choose a job")
    assert panel.start_load() and not panel.start_load()
    assert panel.joblist.set(gif_job.key, "waiting") == "..."
    wait(root, panel)
    assert counts == [2] and panel.summary.get() == "2 GIF(s) wait for review in 2 job(s)"
    assert list(panel.results) == list(panel.joblist.get_children())
    assert panel.joblist.set(video_job.key, "waiting") == "video job"
    assert "off" in panel.joblist.item(video_job.key, "tags")
    assert panel.chosen in (gif_job.key, small.key)
    assert panel.choose(gif_job.key)
    labels = {iid: panel.tree.item(iid, "text") for iid in panel.tree.get_children()}
    assert labels == {"d:" + str(big): "pics  (job folder)", "d:" + str(big / "sub"): "sub"}
    assert not panel.choose(video_job.key) and "video job" in panel.message.get()
    assert panel.chosen == video_job.key and "Video job: replaces each video" in panel.about.get() \
        and not panel.tree.get_children() and not panel.accept_job()     # since 1.28.5: chosen, explained
    assert panel.choose(gif_job.key) and "--media gif --min-size 1K" in panel.about.get()
    assert panel.sort("gif") == "gif" and panel.order == ("gif", True)
    assert panel.tree.get_children()[0] == "d:" + str(big)
    panel.sort("gif")
    assert panel.order == ("gif", False) and panel.tree.get_children()[0] == "d:" + str(big / "sub")
    panel.sort("#0")
    assert panel.order == ("#0", False)
    assert not panel.play_gif() and not panel.reject() and not panel.accept_folder()
    panel.tree.selection_set("f:" + str(second))
    panel.play_both()
    assert opened == [("myviewer --fast", str(second)), ("vlc", str(big / "sub" / "x.mp4"))]
    assert panel.open_folder() == "opened " + str(big / "sub")
    assert panel.reject() and panel.accept_folder() and panel.accept_job()
    panel.tree.selection_set("f:" + str(first))
    assert panel.accept_folder()                       # since 1.28.5: the GIFs of that folder row only
    assert console.runs == [["shrink", str(big), "--media", "gif", "--min-size", "1K", "--reject", str(second)],
                            ["shrink", str(big), "--media", "gif", "--min-size", "1K", "--accept-gif", str(second)],
                            ["shrink", str(big), "--media", "gif", "--accept", "--min-size", "1K"],
                            ["shrink", str(big), "--media", "gif", "--min-size", "1K", "--accept-gif", str(first)]]
    panel.choose(small.key)
    assert not panel.filters() and panel.show([], 3) == 0 and "3 more in downloader" in panel.message.get()
    assert ReviewPanel.size(2_500_000_000) == "2.5 GB"
    panel.loading = {"done": True, "error": "broken", "looked": 0}
    panel.poll_load()
    assert panel.summary.get() == "cannot read the results: broken"
    panel.poll_load()                                         # nothing loading: no change


def test_panel_nothing_to_review_and_errors(root: tk.Tk, tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """No job: an empty list; a failing reader shows its error; a finished command reloads.

    Args:
        root: Main window (fixture).
        tmp_path: Temporary directory (fixture).
        monkeypatch: Patcher (fixture).
    """
    panel = ReviewPanel(root, console=FakeConsole())  # type: ignore[arg-type]
    panel.finished(0)
    wait(root, panel)
    assert panel.summary.get() == "0 GIF(s) wait for review in 0 job(s)" and panel.chosen == ""
    remember(tmp_path, GIF)

    def fail(_self: object, _item: JobResults, _heartbeat: object = None) -> JobResults:
        raise RuntimeError("boom")
    monkeypatch.setattr(ReviewJobs, "load", fail)
    assert panel.start_load()
    wait(root, panel)
    assert panel.summary.get() == "cannot read the results: RuntimeError: boom"

    def oserror(_self: object, _item: JobResults, _heartbeat: object = None) -> JobResults:
        raise OSError("disk")
    monkeypatch.setattr(ReviewJobs, "load", oserror)
    assert panel.start_load()
    wait(root, panel)
    assert panel.summary.get() == "cannot read the results: disk"
    entry = JobEntry(JobSpec(str(tmp_path)), {"media": "gif"})
    assert JobResults(entry).gif and not JobResults(entry).reviewable
    assert isinstance(ReviewJobs.default_registry(), JobRegistry)
    assert DataDir().sub("state") in ReviewJobs.default_registry().path


def test_app_review_menu_and_button(root: tk.Tk, tmp_path: Path) -> None:
    """Jobs > Review GIF results...; the bar button shows only while GIFs wait.

    Args:
        root: Main window (fixture).
        tmp_path: Temporary directory (fixture).
    """
    app = MediaToolsApp(root, CommandCatalog(Cli().parser), FormStore(str(tmp_path / "g.json")),
                        ask=lambda _t, _x: False, refresh_ms=0)
    menubar = root.nametowidget(root.cget("menu"))
    jobs = next(root.nametowidget(menubar.entrycget(i, "menu")) for i in range(menubar.index("end") + 1)
                if menubar.type(i) == "cascade" and menubar.entrycget(i, "label") == "Jobs")
    labels = [jobs.entrycget(i, "label") for i in range(jobs.index("end") + 1) if jobs.type(i) == "command"]
    assert labels[:3] == ["Shrink videos...", "Shrink GIFs...", "Review GIF results..."]
    assert "review..." not in labels
    panel = getattr(app.windows["review"].on_show, "__self__")
    assert isinstance(panel, ReviewPanel)

    def review_buttons() -> list[tk.Misc]:
        """Find the buttons *Review N GIFs...* below the main window.

        Returns:
            The buttons.
        """
        found, todo = [], list(root.winfo_children())
        while todo:
            widget = todo.pop()
            todo += widget.winfo_children()
            if widget.winfo_class() == "TButton" and str(widget.cget("text")).startswith("Review "):
                found.append(widget)
        return found
    assert not any(button.winfo_manager() for button in review_buttons())
    converted(tmp_path / "pics", "x.gif")
    remember(tmp_path / "pics", GIF)
    for _round in range(2):
        panel.start_load()
        wait(root, panel)
        shown = [button for button in review_buttons() if button.winfo_manager()]
        assert len(shown) == 1 and shown[0].cget("text") == "Review 1 GIFs..."
    os.remove(tmp_path / "pics" / "x.mp4")
    panel.start_load()
    wait(root, panel)
    assert not any(button.winfo_manager() for button in review_buttons())
