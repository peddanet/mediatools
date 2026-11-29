"""1.19.0: ``mediatools duplicates --link`` replaces identical copies by hard links, ``--undo`` restores."""
import logging
import os
import time
from pathlib import Path

import pytest

from conftest import make_file
from mediatools.cli import main
from mediatools.core.prompt import Prompt
from mediatools.core.runcontrol import RunControl
from mediatools.dupes import DuplicateFinder, DuplicateLinker

LOG = logging.getLogger("test")


def three_copies(root: Path) -> tuple[Path, Path, Path]:
    """Create three identical videos; the oldest is the expected keeper.

    Args:
        root: Directory.

    Returns:
        Oldest, middle, newest.
    """
    data = b"d" * 2_000_000
    paths = (root / "a/old.mp4", root / "b/mid.mp4", root / "c/new.mp4")
    for number, path in enumerate(paths):
        make_file(path, data)
        os.chmod(path, 0o640 if number else 0o644)
        os.utime(path, ns=(1_700_000_000_000_000_000 + number * 10**12,) * 2)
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


def test_link_and_undo(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """Copies become links to the oldest file; undo gives them their own data and times back.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    old, mid, new = three_copies(tmp_path / "v")
    mid_mtime = os.stat(mid).st_mtime_ns
    assert main(["duplicates", str(tmp_path / "v"), "--link", "--yes"]) == 0
    out = output(capsys)
    assert "plan: 1 group(s), 2 name(s) become hard links, 4.00 GB freed" not in out      # MB, not GB
    assert "plan: 1 group(s), 2 name(s) become hard links, 0.00 GB freed" in out
    assert "done: 2 linked, 0 skipped (changed since planning), 0 error(s)" in out
    assert os.stat(old).st_ino == os.stat(mid).st_ino == os.stat(new).st_ino
    assert os.stat(old).st_nlink == 3 and old.read_bytes() == mid.read_bytes()
    plan = out.split("undo: mediatools duplicates --undo ")[1].split()[0]
    assert oct(os.stat(plan).st_mode & 0o777) == "0o600"
    assert not [n for n in os.listdir(tmp_path / "v/b") if DuplicateLinker.TMP in n]
    assert main(["duplicates", "--undo", plan, "--yes"]) == 0
    assert "done: 2 restored, 0 skipped" in output(capsys)
    assert len({os.stat(p).st_ino for p in (old, mid, new)}) == 3
    assert os.stat(mid).st_mtime_ns == mid_mtime and os.stat(mid).st_mode & 0o777 == 0o640
    assert mid.read_bytes() == old.read_bytes()
    assert main(["duplicates", "--undo", plan, "--yes"]) == 0                 # nothing left to restore
    assert "done: 0 restored, 3 skipped" not in output(capsys)


def test_link_asks_and_can_be_declined(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                       capsys: pytest.CaptureFixture) -> None:
    """Without --yes the plan is shown and nothing changes on "no".

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Attribute patching (fixture).
        capsys: Output capture (fixture).
    """
    old, mid, _new = three_copies(tmp_path / "v")
    monkeypatch.setattr(Prompt, "yes_no", lambda _self, _question, default=False: False)
    assert main(["duplicates", str(tmp_path / "v"), "--link"]) == 0
    out = output(capsys)
    assert "nothing was changed" in out
    assert os.stat(old).st_ino != os.stat(mid).st_ino
    plan = out.split("plan stored: ")[1].split()[0]
    assert main(["duplicates", "--undo", plan]) == 0
    assert "nothing was changed" in output(capsys)


def test_nothing_to_link_and_bad_plan(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """No duplicates: nothing to link; a file that is no plan is refused.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    make_file(tmp_path / "v/one.mp4", b"1" * 2_000_000)
    assert main(["duplicates", str(tmp_path / "v"), "--link", "--yes"]) == 0
    assert "nothing to link" in output(capsys)
    (tmp_path / "plan.json").write_text('{"kind": "other"}', encoding="utf-8")
    assert main(["duplicates", "--undo", str(tmp_path / "plan.json"), "--yes"]) == 1
    assert "cannot read the plan: not a duplicates plan" in output(capsys)


def test_refused_while_shrink_runs(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                   capsys: pytest.CaptureFixture) -> None:
    """--link waits for no running shrink job (it might encode one of the files).

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Attribute patching (fixture).
        capsys: Output capture (fixture).
    """
    monkeypatch.setattr(RunControl, "active_pid", lambda _self: 4242)
    assert main(["duplicates", str(tmp_path), "--link", "--yes"]) == 3
    assert "a shrink job is running" in output(capsys)


def test_changed_files_are_left_alone(tmp_path: Path) -> None:
    """A name changed after planning is skipped; a vanished one too.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    old, mid, new = three_copies(tmp_path)
    finder = DuplicateFinder(str(tmp_path), LOG)
    linker = DuplicateLinker(LOG)
    steps, counts = linker.plan(finder.exact(finder.scan()))
    assert counts["names"] == 2 and DuplicateLinker.keeper([{"links": 1, "stat": os.stat(p), "path": str(p)}
                                                           for p in (new, old)])["path"] == str(old)
    time.sleep(0.01)
    mid.write_bytes(b"x" * 2_000_000)
    os.remove(new)
    assert linker.apply(steps) == {"linked": 0, "skipped": 2, "error": 0}
    assert linker.undo(steps) == {"restored": 0, "skipped": 2, "error": 0}


def test_names_outside_and_other_file_systems(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A copy with a name outside the tree frees nothing; mixed devices are left out.

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Attribute patching (fixture).
    """
    old, mid, new = three_copies(tmp_path / "tree")
    os.link(mid, tmp_path / "outside_mid.mp4")
    os.link(new, tmp_path / "outside_new.mp4")
    finder = DuplicateFinder(str(tmp_path / "tree"), LOG)
    groups = finder.exact(finder.scan())
    _steps, counts = DuplicateLinker(LOG).plan(groups)
    assert DuplicateLinker.keeper(groups[0])["path"] == str(mid)          # most links, then oldest
    assert counts["outside"] == 1 and counts["freed"] == 2_000_000          # only old is freed
    fake = os.stat_result(tuple(os.stat(old))[:2] + (99,) + tuple(os.stat(old))[3:10])
    groups[0][0]["stat"] = fake
    monkeypatch.setattr(DuplicateLinker, "keeper", staticmethod(lambda group: group[0]))
    steps, counts = DuplicateLinker(LOG).plan(groups)
    assert counts["other_fs"] == 1 and not steps


def test_link_error_is_counted(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A failing link or copy is reported and leaves no temporary file.

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Attribute patching (fixture).
    """
    _old, mid, _new = three_copies(tmp_path)
    finder = DuplicateFinder(str(tmp_path), LOG)
    linker = DuplicateLinker(LOG)
    steps, _counts = linker.plan(finder.exact(finder.scan()))
    real_replace = os.replace
    monkeypatch.setattr(os, "replace", lambda *_a: (_ for _ in ()).throw(OSError("disk full")))
    assert linker.apply(steps) == {"linked": 0, "skipped": 0, "error": 2}
    assert not [n for n in os.listdir(mid.parent) if DuplicateLinker.TMP in n]
    monkeypatch.setattr(os, "replace", real_replace)
    assert linker.apply(steps)["linked"] == 2
    monkeypatch.setattr(os, "replace", lambda *_a: (_ for _ in ()).throw(OSError("disk full")))
    assert linker.undo(steps) == {"restored": 0, "skipped": 0, "error": 2}
