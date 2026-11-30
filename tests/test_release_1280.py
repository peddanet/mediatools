"""Release 1.28.0: review of the converted GIFs - list, play, reject, accept per folder."""
import logging
import os
import sqlite3
import time
import tkinter as tk
from pathlib import Path

import pytest

from conftest import needs_ffmpeg
from test_gui_tk import FakeOpener, fixture_root  # noqa: F401  pylint: disable=unused-import
from mediatools.cli import Cli
from mediatools.core.config import Config
from mediatools.core.prompt import Prompt
from mediatools.gifs.command import GifCommand
from mediatools.gifs.records import GifRecords
from mediatools.gifs.rejecter import GifRejecter
from mediatools.gifs.reviewlist import ReviewList
from mediatools.gui.app import MediaToolsApp
from mediatools.gui.catalog import CommandCatalog
from mediatools.gui.formstore import FormStore
from mediatools.gui.mimeapps import MimeApps
from mediatools.gui.opener import Opener
from mediatools.gui.reviewpanel import ReviewHooks, ReviewPanel
from mediatools.gui.settingfield import SettingField
from mediatools.gui.settingsdialog import SettingsDialog, SettingsHooks

LOG = logging.getLogger("test")


def converted(folder: Path, name: str, data: bytes = b"GIF89a-data", video: bytes = b"video") -> Path:
    """Write a GIF, its video and a ``converted`` row.

    Args:
        folder: Folder.
        name: GIF name.
        data: GIF content.
        video: Video content.

    Returns:
        The GIF path.
    """
    folder.mkdir(parents=True, exist_ok=True)
    gif = folder / name
    gif.write_bytes(data)
    (folder / GifRecords.video_name(name)).write_bytes(video)
    GifRecords(str(folder)).put(name, size=len(data), sha256=GifRecords.sha256(str(gif)),
                                video=GifRecords.video_name(name), video_size=len(video), status="converted")
    return gif


def collection(tmp_path: Path) -> Path:
    """Create a collection folder and set it as ``[collection] root``.

    Args:
        tmp_path: Temporary directory.

    Returns:
        The collection folder.
    """
    root = tmp_path / "coll"
    root.mkdir()
    Config().set_value("collection", "root", str(root))
    return root


def status(gif: Path) -> str:
    """Return the recorded status of a GIF.

    Args:
        gif: GIF path.

    Returns:
        Its status.
    """
    return GifRecords(str(gif.parent)).all()[gif.name]["status"]


def test_review_list(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Waiting GIFs per folder; hard links once; stale rows and downloader folders left out.

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Patcher (fixture).
    """
    root = collection(tmp_path)
    first = converted(root / "a", "x.gif")
    converted(root / "a", "y.gif", b"GIF89a-other-data", b"vid2")
    (root / "b").mkdir()
    os.link(first, root / "b" / "x.gif")
    os.link(root / "a" / "x.mp4", root / "b" / "x.mp4")
    GifRecords(str(root / "b")).put("x.gif", size=11, video="x.mp4", video_size=5, status="converted")
    stale = converted(root / "c", "z.gif")
    os.remove(root / "c" / "z.mp4")
    converted(root / "d", "w.gif")
    GifRecords(str(root / "d")).set_status("w.gif", "committed")
    converted(root / "m" / "Videos", "q.gif")
    (root / "m" / "Metadata").mkdir()
    conn = sqlite3.connect(root / "m" / "Metadata" / "media.db")
    conn.execute("CREATE TABLE medias (filename text, downloaded integer)")
    conn.commit()
    conn.close()
    converted(root / "p" / "Images", "k.gif")
    (root / "p" / "Metadata").mkdir()
    conn = sqlite3.connect(root / "p" / "Metadata" / "posts.db")
    conn.execute("CREATE TABLE campaign (id integer)")
    conn.execute("CREATE TABLE post_tier (id integer)")
    conn.commit()
    conn.close()
    beats: list[int] = []
    monkeypatch.setattr(ReviewList, "HEARTBEAT", 0.0)
    listing = ReviewList(str(root), Config().db_name())
    folders = listing.load(beats.append)
    assert [(os.path.basename(f.path), f.action, [os.path.basename(i.gif) for i in f.files]) for f in folders] == \
        [("a", "delete", ["x.gif", "y.gif"]), ("Images", "link", ["k.gif"])]
    assert folders[0].size == 11 + 17 and folders[0].video_size == 5 + 4
    assert listing.left_alone == 1 and beats and stale.exists()


def test_settle_rejected_wins_and_pending() -> None:
    """A rejected name decides the file: no accept through another name, no new conversion."""
    rows = [{"status": "converted"}, {"status": "rejected", "size": 5}]
    item = {"path": "/a.gif", "size": 5, "kind": "plain", "row": None,
            "names": [{"path": "/a.gif", "kind": "plain", "row": rows[0]},
                      {"path": "/b/a.gif", "kind": "plain", "row": rows[1]}]}
    settled = GifCommand.settle([item])  # type: ignore[list-item]
    row = settled[0]["row"] or {}
    assert row["status"] == "rejected"
    assert not GifCommand.pending(settled[0])
    assert not GifCommand.pending(settled[0], retry_failed=True)


def test_search_root(tmp_path: Path) -> None:
    """Further names are searched in the whole collection for a folder inside it.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    root = collection(tmp_path)
    command = GifCommand(str)
    assert command.search_root(str(root / "a")) == str(root)
    assert command.search_root(str(tmp_path / "elsewhere")) == str(tmp_path / "elsewhere")
    Config().set_value("collection", "root", "")
    assert GifCommand(str).search_root(str(root / "a")) == str(root / "a")


def test_reject_all_names(tmp_path: Path) -> None:
    """Reject deletes every .mp4 name, marks every name, keeps the GIF; then nothing to reject.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    root = collection(tmp_path)
    gif = converted(root / "a", "x.gif")
    (root / "b").mkdir()
    os.link(gif, root / "b" / "x.gif")
    os.link(root / "a" / "x.mp4", root / "b" / "x.mp4")
    GifRecords(str(root / "b")).put("x.gif", size=11, video="x.mp4", video_size=5, status="converted")
    rejecter = GifRejecter(GifCommand(str), LOG)
    assert rejecter.reject(str(root), [str(gif)], _no()) == 0
    assert (root / "a" / "x.mp4").exists()                  # declined: nothing changed
    assert rejecter.reject(str(root), [str(gif)], Prompt(assume_yes=True)) == 0
    assert gif.exists() and not (root / "a" / "x.mp4").exists() and not (root / "b" / "x.mp4").exists()
    assert status(gif) == "rejected" and status(root / "b" / "x.gif") == "rejected"
    assert GifRecords(str(root / "a")).all()["x.gif"]["reason"] == GifRejecter.REASON
    assert rejecter.reject(str(root), [str(gif)], Prompt(assume_yes=True)) == 1
    assert rejecter.reject(str(root), [], Prompt(assume_yes=True)) == 0


def _no() -> Prompt:
    """Give a prompt that answers no.

    Returns:
        The prompt.
    """
    return Prompt(input_func=lambda _question: "n")


def test_reject_leaves_a_foreign_video(tmp_path: Path) -> None:
    """A video of another size is not deleted; the GIF stays converted.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    root = collection(tmp_path)
    gif = converted(root / "a", "x.gif")
    (root / "a" / "x.mp4").write_bytes(b"something else")
    assert GifRejecter(GifCommand(str), LOG).reject(str(root), [str(gif)], Prompt(assume_yes=True)) == 1
    assert (root / "a" / "x.mp4").exists() and status(gif) == "converted"
    assert GifRejecter(GifCommand(str), LOG).video_ok(str(root / "missing.mp4"), 5)


@needs_ffmpeg
def test_cli_reject_and_accept_folder(tmp_path: Path) -> None:
    """``shrink --media gif --reject`` and ``--accept FOLDER`` (further names in the whole collection).

    Args:
        tmp_path: Temporary directory (fixture).
    """
    root = collection(tmp_path)
    keep = converted(root / "a", "keep.gif")
    gone = converted(root / "a", "gone.gif", b"GIF89a-second", b"vid")
    (root / "_flat").mkdir()
    os.link(gone, root / "_flat" / "gone.gif")               # a further name outside the folder
    assert Cli().main(["shrink", "--media", "gif", "--reject", str(keep), "--yes"]) == 0
    assert status(keep) == "rejected" and not (root / "a" / "keep.mp4").exists()
    assert Cli().main(["shrink", "--media", "video", "--reject", str(keep)]) == 2
    assert Cli().main(["shrink", "--media", "gif", "--reject", str(keep), "--accept"]) == 2
    assert Cli().main(["shrink", str(root / "a"), "--media", "gif", "--accept", "--yes"]) == 0
    assert keep.exists() and not gone.exists() and status(gone) == "committed"
    assert not (root / "_flat" / "gone.gif").exists() and (root / "_flat" / "gone.mp4").exists()


def test_reject_hidden_from_the_shrink_form() -> None:
    """The job dialog does not offer --reject; the command line has it."""
    spec = CommandCatalog(Cli().parser).command("shrink")
    assert spec.option("--reject") is None and spec.option("--accept") is not None
    assert Cli().parser.parse_args(["shrink", "--media", "gif", "--reject", "a.gif", "--reject", "b.gif"]
                                   ).reject == ["a.gif", "b.gif"]


def test_mime_apps(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Programs that declare a type; the first entry of a name wins; codes and quotes handled.

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Patcher (fixture).
    """
    home, system = tmp_path / "home" / "applications", tmp_path / "sys" / "applications"
    home.mkdir(parents=True)
    system.mkdir(parents=True)
    entries = {
        (home, "viewer.desktop"): "[Desktop Entry]\nName=Viewer\nName[de]=Betrachter\nExec=viewer --x %U\n"
                                  "MimeType=image/png;image/gif;\n",
        (system, "viewer.desktop"): "[Desktop Entry]\nName=Old\nExec=old %f\nMimeType=image/gif;\n",
        (system, "flat.desktop"): "[Desktop Entry]\nName=Flat\nExec=flatpak run org.x.App --file-forwarding "
                                  "org.x.App @@ %F @@\nMimeType=image/gif\n",
        (system, "gone.desktop"): "[Desktop Entry]\nName=Gone\nExec=gone %f\nTryExec=no-such-program-x\n"
                                  "MimeType=image/gif;\n",
        (system, "hidden.desktop"): "[Desktop Entry]\nName=Hidden\nExec=hid %f\nHidden=true\nMimeType=image/gif;\n",
        (system, "link.desktop"): "[Desktop Entry]\nType=Link\nName=Link\nExec=l\nMimeType=image/gif;\n",
        (system, "pct.desktop"): "[Desktop Entry]\n# c\nName=Pct\nExec=pct 100%% %f\nMimeType=video/mp4;\n"
                                 "[Desktop Action x]\nExec=other\n",
        (system, "bad.desktop"): "[Desktop Entry]\nName=Bad\nExec=bad \"unclosed %f\nMimeType=image/gif;\n",
    }
    for (folder, name), text in entries.items():
        (folder / name).write_text(text, encoding="utf-8")
    apps = MimeApps([str(home), str(system), str(tmp_path / "missing")])
    assert apps.programs("image/gif") == [("Flat", "flatpak run org.x.App --file-forwarding org.x.App @@ @@"),
                                          ("Viewer", "viewer --x")]
    assert apps.programs("video/mp4") == [("Pct", "pct 100%")]
    assert not MimeApps.read_entry(str(tmp_path / "none.desktop"))
    monkeypatch.setenv("XDG_DATA_HOME", str(tmp_path / "home"))
    monkeypatch.setenv("XDG_DATA_DIRS", str(tmp_path / "sys"))
    assert MimeApps().folders == [str(home), str(system)]


def test_opener_from_command(tmp_path: Path) -> None:
    """A command with arguments gets the path at its end; a missing program is named.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    marker = tmp_path / "args"
    script = tmp_path / "show.sh"
    script.write_text(f'#!/bin/sh\necho "$@" > "{marker}.tmp" && mv "{marker}.tmp" "{marker}"\n', encoding="utf-8")
    script.chmod(0o755)
    opener = Opener.from_command(f"{script} --one 'two words'")
    assert opener.open("/x.gif") == "opened /x.gif"
    end = time.monotonic() + 10
    while not marker.exists() and time.monotonic() < end:
        time.sleep(0.02)
    assert marker.read_text(encoding="utf-8").strip() == "--one two words /x.gif"
    assert Opener.from_command("no-such-viewer-x").open("/y").startswith("no-such-viewer-x is not installed")
    assert Opener.from_command("").label == "xdg-open" and Opener.from_command("'bad").label == "xdg-open"
    assert Opener.from_command("xdg-open").args == ()


def test_program_field() -> None:
    """Quotes must balance; a missing program is only noted."""
    field = SettingField("review", "gif_viewer", "GIF viewer", "program", mime="image/gif", empty=False)
    assert field.check("'unbalanced") == "unbalanced quotes"
    assert field.check("sh -c 'x'") is None and field.warning("sh -c 'x'") is None
    assert field.warning("no-such-viewer-x") == "not found on the search path"
    assert field.warning("'bad") is None and field.check("") == "must not be empty"
    assert Config().get("review", "gif_viewer") == "xdg-open" and Config().get("review", "video_player") == "vlc"


def test_settings_review_section(root: tk.Tk) -> None:
    """The Review section offers xdg-open and the programs that declare the type.

    Args:
        root: Main window (fixture).
    """
    asked: list[str] = []

    def programs(mime: str) -> list[tuple[str, str]]:
        """Record the type, offer one viewer for GIFs.

        Args:
            mime: File type.

        Returns:
            ``(name, command)`` pairs.
        """
        asked.append(mime)
        return [("Viewer", "viewer --x")] if mime == "image/gif" else []
    dialog = SettingsDialog(root, hooks=SettingsHooks(programs=programs), opener=FakeOpener())
    assert dialog.select(dialog.sections.get_children().index("Review")) == "Review"
    assert asked == ["image/gif", "video/mp4"]
    dialog.variables["review.gif_viewer"].set("viewer --x")
    assert dialog.save() == ["review.gif_viewer"] and Config().get("review", "gif_viewer") == "viewer --x"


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


def test_review_panel(root: tk.Tk, tmp_path: Path) -> None:
    """Load in a thread, list, play with the [review] programs, reject and accept commands.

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
    console = FakeConsole()
    panel = ReviewPanel(root, ReviewHooks(counted=counts.append, opener=opener), console)  # type: ignore[arg-type]
    assert not panel.start_load() and "not set" in panel.summary.get()
    assert not panel.accept_all() and panel.message.get() == "load the list first"
    coll = collection(tmp_path)
    gif = converted(coll / "a", "x.gif")
    Config().set_value("review", "gif_viewer", "myviewer --fast")
    assert panel.start_load() and not panel.start_load()        # a load is running
    end = time.monotonic() + 20
    while panel.loading is not None and time.monotonic() < end:
        root.update()
        time.sleep(0.05)
    assert counts == [1] and panel.summary.get().startswith("waiting: 1 GIF(s) in 1 folder(s)")
    assert panel.tree.item("d:" + str(coll / "a"), "text") == "a"
    assert not panel.play_gif() and "select" in panel.message.get()
    assert panel.open_folder() == "select a folder or a GIF" and not panel.accept_folder() and not panel.reject()
    panel.tree.selection_set("f:" + str(gif))
    panel.play_both()
    assert opened == [("myviewer --fast", str(gif)), ("vlc", str(coll / "a" / "x.mp4"))]
    assert panel.open_folder() == "opened " + str(coll / "a")
    assert panel.reject() and panel.accept_folder() and panel.accept_all()
    assert console.runs == [["shrink", "--media", "gif", "--reject", str(gif)],
                            ["shrink", str(coll / "a"), "--media", "gif", "--accept"],
                            ["shrink", str(coll), "--media", "gif", "--accept"]]
    panel.tree.selection_set("d:" + str(coll / "a"))
    assert panel.selected_folder() == str(coll / "a") and panel.selected_files() == []
    assert panel.show([], 3) == 0 and "3 more in downloader folders" in panel.summary.get()
    assert ReviewPanel.size(2_500_000_000) == "2.5 GB"
    panel.loading = {"done": True, "error": "broken", "result": None, "left": 0, "looked": 0}
    panel.poll_load()
    assert panel.summary.get() == "cannot read the list: broken"
    panel.poll_load()                                         # nothing loading: no change


def test_review_panel_load_error(root: tk.Tk, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An error in the loading thread is shown, the window stays usable; a finished command reloads.

    Args:
        root: Main window (fixture).
        tmp_path: Temporary directory (fixture).
        monkeypatch: Patcher (fixture).
    """
    collection(tmp_path)
    panel = ReviewPanel(root, console=FakeConsole())  # type: ignore[arg-type]

    def fail(_self: object, _heartbeat: object = None) -> list:
        raise RuntimeError("boom")
    monkeypatch.setattr(ReviewList, "load", fail)
    panel.finished(0)
    end = time.monotonic() + 20
    while panel.loading is not None and time.monotonic() < end:
        root.update()
        time.sleep(0.05)
    assert panel.summary.get() == "cannot read the list: RuntimeError: boom"

    def oserror(_self: object, _heartbeat: object = None) -> list:
        raise OSError("disk")
    monkeypatch.setattr(ReviewList, "load", oserror)
    assert panel.start_load()
    while panel.loading is not None and time.monotonic() < end:
        root.update()
        time.sleep(0.05)
    assert panel.summary.get() == "cannot read the list: disk"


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
    coll = collection(tmp_path)
    converted(coll / "a", "x.gif")
    panel.root = str(coll)
    panel.show(ReviewList(str(coll), Config().db_name()).load())
    shown = [button for button in review_buttons() if button.winfo_manager()]
    assert len(shown) == 1 and shown[0].cget("text") == "Review 1 GIFs..."
    panel.show(ReviewList(str(coll), Config().db_name()).load())
    assert len([button for button in review_buttons() if button.winfo_manager()]) == 1
    panel.show([])
    assert not any(button.winfo_manager() for button in review_buttons())
