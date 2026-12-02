"""Release 1.29.0: permanent base, restore, shell question and the snapshot window."""
import argparse
import logging
import os
import sys
import tkinter as tk
from datetime import datetime
from pathlib import Path

import pytest

from conftest import make_file, needs_rsync
from test_gui_tk import fixture_root  # noqa: F401  pylint: disable=unused-import
from test_snapshot import needs_rsnapshot, settings_for, snapshotter
from mediatools.cli import main
from mediatools.core.config import Config
from mediatools.core.prompt import Prompt
from mediatools.gui.snapshotpanel import SnapshotHooks, SnapshotPanel
from mediatools.snapshot import (RestoreRequest, RsnapshotConf, SnapshotEntry, SnapshotListing,
                                 SnapshotRestorer, SnapshotSettings)
from mediatools.snapshot import command as command_module
from mediatools.snapshot.command import SnapshotCommand

LOG = logging.getLogger("t1290")


def layout(tmp_path: Path) -> tuple[Path, Path, Path]:
    """Create a source and a base on a fake disk; the snapshot root lies inside the base.

    The base holds one file that the source changed, one that it kept and
    one that the source no longer has.

    Args:
        tmp_path: Temporary directory.

    Returns:
        Source, disk and base.
    """
    source = tmp_path / "home/u"
    disk = tmp_path / "disk"
    base = disk / "u"
    make_file(source / "media/same.bin", b"s" * 4000)
    make_file(base / "media/same.bin", b"s" * 4000)
    same = os.stat(source / "media/same.bin")
    os.utime(base / "media/same.bin", ns=(same.st_atime_ns, same.st_mtime_ns))
    os.chmod(base / "media/same.bin", same.st_mode)
    os.link(source / "media/same.bin", source / "media/same_link.bin")
    make_file(source / "media/changed.bin", b"new" * 5000)
    make_file(base / "media/changed.bin", b"original" * 1000)
    make_file(base / "only_in_base.txt", b"kept")
    return source, disk, base


def base_settings(datadir: Path, tmp_path: Path, extra: str = "") -> SnapshotSettings:
    """Write a configuration whose snapshot root lies inside the base.

    Args:
        datadir: Test data directory.
        tmp_path: Temporary directory.
        extra: Further lines of ``[snapshot]``.

    Returns:
        The settings.
    """
    source, disk, _base = layout(tmp_path)
    return settings_for(datadir, source, disk, "root = u/rsnapshot\n" + extra)


# -- settings and configuration --------------------------------------------
def test_settings_base_and_links(datadir: Path, tmp_path: Path) -> None:
    """The base may hold the root, not lie in it; rsync gets the link folder.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
    """
    disk = tmp_path / "disk"
    settings = settings_for(datadir, tmp_path / "src", disk, f"root = u/rs\nbase = {disk}/u")
    assert settings.base == str(disk / "u")
    assert settings.base_links() == str(disk / "u/rs/.base/localhost")
    assert settings.base_anchor() == str(disk / "u/rs/.base/localhost") + str(tmp_path / "src")
    assert f"+rsync_long_args=--link-dest={settings.base_links()}/" in RsnapshotConf(settings).render()
    plain = settings_for(datadir, tmp_path / "src", disk)
    assert plain.base == "" and "link-dest" not in RsnapshotConf(plain).render()
    for wrong in (f"{disk}/u/rs", f"{disk}/u/rs/inner"):
        with pytest.raises(SystemExit, match="base must not"):
            settings_for(datadir, tmp_path / "src", disk, f"root = u/rs\nbase = {wrong}")


def test_template_and_sample_name_the_base() -> None:
    """The built-in template and the sample explain ``[snapshot] base``."""
    sample = (Path(__file__).parent.parent / "examples/config.ini.sample").read_text(encoding="utf-8")
    assert "base =" in Config.TEMPLATE and sample == Config.TEMPLATE


# -- base ------------------------------------------------------------------
@needs_rsync
def test_set_base_close_copy(datadir: Path, tmp_path: Path) -> None:
    """A copy within the limit is stored after a yes; a no stores nothing.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
    """
    settings = base_settings(datadir, tmp_path, "exclude = media/changed.bin")
    base = str(tmp_path / "disk/u")
    assert snapshotter(settings, tmp_path, answer="n").set_base(base) == 1
    assert Config().get("snapshot", "base") == ""
    assert snapshotter(settings, tmp_path, answer="y").set_base(base) == 0
    assert Config().get("snapshot", "base") == base
    assert os.path.isdir(settings.root)


@needs_rsync
def test_set_base_divergent(datadir: Path, tmp_path: Path) -> None:
    """A base that differs much needs a yes, or -y with --accept-divergence.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
    """
    settings = base_settings(datadir, tmp_path)
    base = str(tmp_path / "disk/u")
    assert snapshotter(settings, tmp_path, answer="").set_base(base) == 1       # default no
    assert snapshotter(settings, tmp_path, assume_yes=True).set_base(base) == 1
    assert Config().get("snapshot", "base") == ""
    assert snapshotter(settings, tmp_path, assume_yes=True).set_base(base, accept_divergence=True) == 0
    assert Config().get("snapshot", "base") == base


@needs_rsync
def test_set_base_location_checks(datadir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Missing folders, folders in the root, on another disk or in the source are refused.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
        monkeypatch: Patcher (fixture).
    """
    settings = base_settings(datadir, tmp_path)
    snap = snapshotter(settings, tmp_path)
    os.makedirs(os.path.join(settings.root, "alpha.0"))
    assert snap.set_base(str(tmp_path / "disk/missing")) == 1
    assert snap.set_base(os.path.join(settings.root, "alpha.0")) == 1
    assert snap.set_base(str(tmp_path / "home/u/media")) == 1          # overlaps the source
    real_stat = os.stat

    def other_device(path: str, *args, **kwargs) -> os.stat_result:
        """Report another device for the base candidate.

        Args:
            path: Path to stat.
            *args: Further arguments.
            **kwargs: Keyword arguments.

        Returns:
            The real result, with another device for the candidate.
        """
        result = real_stat(path, *args, **kwargs)
        if str(path).endswith("/disk/u"):
            values = list(result)
            values[2] = result.st_dev + 1
            return os.stat_result(values)
        return result
    monkeypatch.setattr(os, "stat", other_device)
    assert snap.set_base(str(tmp_path / "disk/u")) == 1
    monkeypatch.undo()
    snap.probe.rsync = "false"
    assert snap.set_base(str(tmp_path / "disk/u")) == 1                # probe failed


# -- runs on a base ----------------------------------------------------------
@needs_rsync
@needs_rsnapshot
def test_run_links_to_base_and_never_writes_it(datadir: Path, tmp_path: Path) -> None:
    """Unchanged files share the base's inode; the base keeps every byte and inode.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
    """
    settings = base_settings(datadir, tmp_path, "max_deletions = 0")
    base = tmp_path / "disk/u"
    snapshotter(settings, tmp_path, assume_yes=True).set_base(str(base), accept_divergence=True)
    settings = SnapshotSettings.from_config(Config())
    before = {p: (os.stat(p).st_ino, os.stat(p).st_mtime_ns, p.read_bytes())
              for p in (base / "media/same.bin", base / "media/changed.bin", base / "only_in_base.txt")}
    assert snapshotter(settings, tmp_path, assume_yes=True).run() == 0     # limit 0 not used on a base
    mirror = Path(settings.mirror(os.path.join(settings.root, "alpha.0")))
    assert os.stat(mirror / "media/same.bin").st_ino == before[base / "media/same.bin"][0]
    assert os.stat(mirror / "media/same_link.bin").st_ino == before[base / "media/same.bin"][0]
    assert os.stat(mirror / "media/changed.bin").st_ino != before[base / "media/changed.bin"][0]
    assert not (mirror / "only_in_base.txt").exists()
    for path, (inode, mtime, data) in before.items():
        assert (os.stat(path).st_ino, os.stat(path).st_mtime_ns, path.read_bytes()) == (inode, mtime, data)
    assert os.readlink(settings.base_anchor()) == str(base)
    # second run: the newest snapshot is the mirror now, the link stays
    assert snapshotter(settings, tmp_path, assume_yes=True).run() == 0
    names = [e.name for e in SnapshotListing(settings).entries()]
    assert names[-1] == "base" and "alpha.0" in names and "alpha.1" in names


@needs_rsync
def test_base_link_repairs_and_refuses(datadir: Path, tmp_path: Path) -> None:
    """A wrong link is replaced, a real folder in its place stops the run.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
    """
    settings = base_settings(datadir, tmp_path, f"base = {tmp_path}/disk/u")
    snap = snapshotter(settings, tmp_path)
    anchor = settings.base_anchor()
    os.makedirs(os.path.dirname(anchor))
    os.symlink("/elsewhere", anchor)
    Path(anchor + ".new").write_text("stale", encoding="utf-8")
    assert snap._base_link()  # pylint: disable=protected-access
    assert os.readlink(anchor) == settings.base
    assert snap._base_link()  # pylint: disable=protected-access
    os.remove(anchor)
    os.makedirs(anchor)
    assert not snap._base_link()  # pylint: disable=protected-access
    missing = settings_for(datadir, tmp_path / "home/u", tmp_path / "disk", f"base = {tmp_path}/gone")
    assert not snapshotter(missing, tmp_path)._base_link()  # pylint: disable=protected-access
    plain = settings_for(datadir, tmp_path / "home/u", tmp_path / "disk")
    assert snapshotter(plain, tmp_path)._base_link()  # pylint: disable=protected-access


@needs_rsync
def test_run_on_base_space_and_probe_errors(datadir: Path, tmp_path: Path,
                                            monkeypatch: pytest.MonkeyPatch) -> None:
    """Too little space or a failing probe stop the first run on a base.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
        monkeypatch: Patcher (fixture).
    """
    settings = base_settings(datadir, tmp_path, f"base = {tmp_path}/disk/u")
    os.makedirs(settings.root)
    snap = snapshotter(settings, tmp_path, assume_yes=True)
    monkeypatch.setattr("mediatools.snapshot.snapshotter.FsCheck.free_bytes", lambda _disk: 1)
    assert snap.run(dry_run=True) == 1
    monkeypatch.undo()
    assert snap.run(dry_run=True) == 0
    snap.probe.rsync = "false"
    assert snap.run(dry_run=True) == 1


# -- listing ---------------------------------------------------------------
def test_listing(datadir: Path, tmp_path: Path) -> None:
    """States are listed newest first with the base last; other folders are ignored.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
    """
    settings = base_settings(datadir, tmp_path, f"base = {tmp_path}/disk/u")
    for number, name in enumerate(("alpha.1", "alpha.0", ".sync", "stand0", "other", "beta.x")):
        os.makedirs(settings.mirror(os.path.join(settings.root, name)))
        os.utime(os.path.join(settings.root, name), (1_000_000 + number, 1_000_000 + number))
    os.makedirs(os.path.join(settings.root, "alpha.5"))                 # no mirror inside
    entries = SnapshotListing(settings).entries()
    assert [e.name for e in entries] == ["stand0", ".sync", "alpha.0", "alpha.1", "base"]
    assert [e.kind for e in entries][1] == "sync" and entries[-1].kind == "base"
    assert SnapshotListing(settings).find("nothing") is None
    entry = SnapshotEntry("alpha.0", "snapshot", datetime(2026, 12, 2, 1, 2), "/p")
    assert entry.line() == "alpha.0\tsnapshot\t2026-12-02 01:02\t/p"
    assert not SnapshotListing(settings_for(datadir, tmp_path, tmp_path / "nodisk")).entries()


# -- restore -----------------------------------------------------------------
def restore_setup(datadir: Path, tmp_path: Path, answer: str = "y") -> tuple[SnapshotRestorer, Path]:
    """Prepare a snapshot ``alpha.0`` and a restorer.

    Args:
        datadir: Test data directory.
        tmp_path: Temporary directory.
        answer: Answer to the question before removing files.

    Returns:
        The restorer and the source.
    """
    source = tmp_path / "home/u"
    settings = settings_for(datadir, source, tmp_path / "disk", "exclude = .cache/")
    mirror = Path(settings.mirror(os.path.join(settings.root, "alpha.0")))
    make_file(mirror / "docs/a.txt", b"from snapshot")
    os.link(mirror / "docs/a.txt", mirror / "docs/a_link.txt")
    make_file(source / "docs/a.txt", b"edited")
    make_file(source / "docs/extra.txt", b"new on the computer")
    make_file(source / ".cache/c", b"cache")
    return SnapshotRestorer(settings, LOG, Prompt(False, lambda _q: answer)), source


@needs_rsync
def test_restore_variants(datadir: Path, tmp_path: Path) -> None:
    """Dry run changes nothing; a target folder and one file work; hard links stay.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
    """
    restorer, source = restore_setup(datadir, tmp_path)
    assert restorer.restore(RestoreRequest("alpha.0", dry_run=True, delete=True)) == 0
    assert (source / "docs/a.txt").read_bytes() == b"edited"
    target = tmp_path / "restored"
    assert restorer.restore(RestoreRequest("alpha.0", "docs", target=str(target))) == 0
    assert (target / "docs/a.txt").read_bytes() == b"from snapshot"
    assert os.stat(target / "docs/a.txt").st_ino == os.stat(target / "docs/a_link.txt").st_ino
    assert restorer.restore(RestoreRequest("alpha.0", "docs/a.txt", target=str(tmp_path / "one"))) == 0
    assert (tmp_path / "one/docs/a.txt").read_bytes() == b"from snapshot"
    os.utime(source / "docs/a.txt", (4_000_000_000, 4_000_000_000))
    assert restorer.restore(RestoreRequest("alpha.0", "docs", update=True)) == 0
    assert (source / "docs/a.txt").read_bytes() == b"edited"           # newer file kept


@needs_rsync
def test_restore_delete_asks_and_protects_excludes(datadir: Path, tmp_path: Path) -> None:
    """--delete asks first; excluded files of the target survive a full restore.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
    """
    restorer, source = restore_setup(datadir, tmp_path, answer="n")
    assert restorer.restore(RestoreRequest("alpha.0", delete=True)) == 1
    assert (source / "docs/extra.txt").exists()
    restorer.prompt = Prompt(False, lambda _q: "y")
    assert restorer.restore(RestoreRequest("alpha.0", delete=True)) == 0
    assert not (source / "docs/extra.txt").exists()
    assert (source / ".cache/c").read_bytes() == b"cache"
    assert (source / "docs/a.txt").read_bytes() == b"from snapshot"


@needs_rsync
def test_restore_refusals(datadir: Path, tmp_path: Path) -> None:
    """Bad paths, unknown states, missing parts and rsync errors return 1.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
    """
    restorer, _source = restore_setup(datadir, tmp_path)
    assert SnapshotRestorer.clean_part("/abs") is None
    assert SnapshotRestorer.clean_part("a/../b") is None
    assert SnapshotRestorer.clean_part("/docs/") is None
    assert SnapshotRestorer.clean_part("docs/") == "docs"
    assert restorer.restore(RestoreRequest("alpha.0", "../x")) == 1
    assert restorer.restore(RestoreRequest("alpha.9")) == 1
    assert restorer.restore(RestoreRequest("alpha.0", "nothing")) == 1
    restorer.rsync = "false"
    assert restorer.restore(RestoreRequest("alpha.0", "docs")) == 1


# -- shell question and command line -----------------------------------------
def test_ask_ready(datadir: Path, tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """One line without disk, root or while running; otherwise the question.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    settings = settings_for(datadir, tmp_path / "home/u", tmp_path / "disk")
    snap = snapshotter(settings, tmp_path, answer="y")
    snap.ismount = lambda _p: False
    assert not snap.ask_ready() and "not attached" in capsys.readouterr().out
    snap.ismount = lambda _p: True
    assert not snap.ask_ready() and "no snapshot root" in capsys.readouterr().out
    os.makedirs(os.path.join(settings.root, "alpha.0"))
    Path(snap.conf.lock_file).write_text(str(os.getpid()), encoding="utf-8")
    assert not snap.ask_ready() and "in progress" in capsys.readouterr().out
    Path(snap.conf.lock_file).write_text("0", encoding="utf-8")
    assert snap.ask_ready()
    Path(snap.conf.lock_file).write_text("x", encoding="utf-8")
    assert snap.running_pid() is None
    Path(snap.conf.lock_file).write_text("999999999", encoding="utf-8")
    assert snap.running_pid() is None


def test_command_ask(datadir: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Silent without terminal or configuration; runs after a yes.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
        monkeypatch: Patcher (fixture).
    """
    args = argparse.Namespace(action="ask", yes=False)
    monkeypatch.setattr(sys.stdin, "isatty", lambda: False, raising=False)
    assert SnapshotCommand().run(args) == 0
    monkeypatch.setattr(sys.stdin, "isatty", lambda: True, raising=False)
    assert SnapshotCommand().run(args) == 0                              # not configured
    settings_for(datadir, tmp_path / "home/u", tmp_path / "disk")
    calls: list[bool] = []
    monkeypatch.setattr(command_module.Snapshotter, "ask_ready", lambda self: bool(calls) or False)
    assert SnapshotCommand().run(args) == 0
    calls.append(True)
    monkeypatch.setattr(command_module.Snapshotter, "run",
                        lambda self, dry_run=False, now=None, confirmed=False: 7 if confirmed else 0)
    assert SnapshotCommand().run(args) == 7


@needs_rsync
def test_cli_list_restore_and_missing_arguments(datadir: Path, tmp_path: Path,
                                                capsys: pytest.CaptureFixture) -> None:
    """``snapshot list`` prints tab-separated lines; restore runs; missing arguments explain.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    restore_setup(datadir, tmp_path)
    assert main(["snapshot", "list"]) == 0
    assert capsys.readouterr().out.startswith("alpha.0\tsnapshot\t")
    assert main(["snapshot", "restore", "alpha.0", "docs", "--dry-run"]) == 0
    for action in ("base", "adopt", "restore"):
        with pytest.raises(SystemExit, match=action):
            main(["snapshot", action])


# -- window --------------------------------------------------------------------
class RecordingConsole:
    """Records command lines instead of running them."""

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
        assert shown.startswith("mediatools snapshot")
        self.runs.append(args)
        return True


class RecordingOpener:
    """Records opened paths."""

    opened: list[str] = []

    def open(self, path: str) -> str:
        """Record a path.

        Args:
            path: Opened path.

        Returns:
            A message.
        """
        self.opened.append(path)
        return "opened " + path


def test_snapshot_window(datadir: Path, tmp_path: Path, root: tk.Tk) -> None:
    """The window lists the states and builds the command lines from the form.

    Args:
        datadir: Test data directory (fixture).
        tmp_path: Temporary directory (fixture).
        root: Hidden Tk main window (fixture).
    """
    picks: list[str] = []
    hooks = SnapshotHooks(opener=RecordingOpener, pick_folder=lambda _initial, _title: picks.pop(0))
    console = RecordingConsole()
    panel = SnapshotPanel(root, hooks, console)  # type: ignore[arg-type]
    panel.load()
    assert "Settings" in panel.status.get() and not panel.tree.get_children()
    assert not panel.set_base() and "Error" in panel.message.get()     # not configured, no dialog
    settings = base_settings(datadir, tmp_path, f"base = {tmp_path}/disk/u")
    mirror = settings.mirror(os.path.join(settings.root, "alpha.0"))
    os.makedirs(os.path.join(mirror, "docs/sub"))
    assert panel.selected() is None and panel.open_selected() == "" and panel.choose_part() == ""
    assert not panel.restore()
    panel.load()
    assert panel.tree.get_children() == ("alpha.0", "base")
    panel.dry_run.set(True)
    assert panel.run_snapshot() and panel.check()
    picks.extend(["", str(tmp_path / "disk/u")])
    assert not panel.set_base()
    assert panel.set_base()
    assert panel.open_selected() == "opened " + mirror
    picks.extend(["", os.path.join(mirror, "docs/sub"), str(tmp_path), mirror])
    assert panel.choose_part() == ""
    assert panel.choose_part() == "docs/sub"
    assert panel.choose_part() == "" and "not inside" in panel.message.get()
    assert panel.choose_part() == "" and panel.part.get() == ""
    panel.part.set("docs")
    panel.delete.set(True)
    assert panel.restore()
    assert console.runs == [
        ["snapshot", "run", "--dry-run"], ["snapshot", "check"],
        ["snapshot", "base", str(tmp_path / "disk/u")],
        ["snapshot", "restore", "alpha.0", "docs", "--target",
         os.path.join(os.path.expanduser(SnapshotPanel.RESTORE_FOLDER), "alpha.0"),
         "--dry-run", "--update", "--delete"]]
    panel.elsewhere.set(False)
    panel.restore_dry.set(False)
    panel.update.set(False)
    panel.delete.set(False)
    panel.part.set("")
    assert panel.restore_args(panel.entries["base"]) == ["snapshot", "restore", "base"]
