"""1.17.5: every directory gets a shrink database of its own (shared files are split)."""
import contextlib
import logging
import os
import sqlite3
from pathlib import Path

import pytest

from conftest import make_file
from test_shrink_run import build
from mediatools.cli import main
from mediatools.shrink import ShrinkDatabase, ShrinkOptions
from mediatools.shrink.dbcommand import DatabaseCommand

LOG = logging.getLogger("test")


def shared_pair(tmp_path: Path) -> tuple[Path, Path]:
    """Create directories a and b whose database is one file with two hard links.

    a holds ``same.mp4`` (recorded as done) and ``bad.mp4`` (recorded as
    failed); b holds a different ``same.mp4`` that was never shrunk.

    Args:
        tmp_path: Temporary directory.

    Returns:
        The two directories.
    """
    a, b = tmp_path / "c/a", tmp_path / "c/b"
    make_file(a / "same.mp4", b"a" * 50)
    make_file(a / "bad.mp4", b"x" * 30)
    make_file(b / "same.mp4", b"b" * 55)
    database = ShrinkDatabase(str(a))
    database.ensure()
    database.record(str(a / "same.mp4"))
    database.record_failure(str(a / "bad.mp4"), "FAILED", "encode or validation failed")
    with contextlib.closing(sqlite3.connect(database.path)) as conn:
        with conn:
            conn.execute("DELETE FROM meta")            # as written by an older release
    os.link(database.path, b / ShrinkDatabase.NAME)
    return a, b


def table(directory: Path, sql: str) -> list[tuple]:
    """Run a query on a directory's database.

    Args:
        directory: Directory.
        sql: Query.

    Returns:
        All rows.
    """
    with contextlib.closing(sqlite3.connect(directory / ShrinkDatabase.NAME)) as conn:
        return conn.execute(sql).fetchall()


def test_shared_file_hides_videos_and_own_splits_it(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """A shared database lets a foreign row hide a video; own() gives b its own file.

    Args:
        tmp_path: Temporary directory (fixture).
        caplog: Log capture (fixture).
    """
    a, b = shared_pair(tmp_path)
    assert ShrinkDatabase(str(b)).status(str(b / "same.mp4")) == "changed"      # wrongly "processed"
    found = ShrinkDatabase(str(b)).foreign()
    assert found == {"files": [str(a / "same.mp4")], "failures": ["bad.mp4"], "hidden": ["same.mp4"]}
    with caplog.at_level(logging.WARNING, logger="test"):
        result = ShrinkDatabase(str(b), LOG).own()
    assert result == {"links": 2, "files": 1, "failures": 1, "hidden": 1}
    assert "was shared by 2 directories (hard links), now a file of its own" in caplog.text
    assert os.stat(b / ShrinkDatabase.NAME).st_nlink == 1 and os.stat(a / ShrinkDatabase.NAME).st_nlink == 1
    assert ShrinkDatabase(str(b)).status(str(b / "same.mp4")) == "todo"
    assert table(b, "SELECT * FROM files") == [] and table(b, "SELECT * FROM failures") == []
    assert table(b, "SELECT value FROM meta") == [(str(b),)]
    assert ShrinkDatabase(str(a), LOG).own() == {"links": 1, "files": 0, "failures": 0, "hidden": 0}
    assert ShrinkDatabase(str(a)).status(str(a / "same.mp4")) == "done"         # a keeps its rows
    assert ShrinkDatabase(str(a)).failure(str(a / "bad.mp4")) == "FAILED"
    assert ShrinkDatabase(str(a)).own() is None and ShrinkDatabase(str(b)).own() is None   # once only


def test_rows_of_moved_collections_are_kept(tmp_path: Path) -> None:
    """A row whose stored directory no longer exists still belongs here (moved collection).

    Args:
        tmp_path: Temporary directory (fixture).
    """
    here = tmp_path / "c/new"
    make_file(here / "clip.mp4", b"c" * 40)
    database = ShrinkDatabase(str(here))
    database.ensure()
    with contextlib.closing(sqlite3.connect(database.path)) as conn:
        with conn:
            conn.execute("INSERT INTO files VALUES (?, 40, '')", (str(tmp_path / "gone/clip.mp4"),))
            conn.execute("INSERT INTO files VALUES (?, 40, '')", (str(tmp_path / "c/other/x.mp4"),))
            conn.execute("DELETE FROM meta")
    os.makedirs(tmp_path / "c/other")
    assert ShrinkDatabase(str(here)).own() == {"links": 1, "files": 1, "failures": 0, "hidden": 0}
    assert table(here, "SELECT path FROM files") == [(str(tmp_path / "gone/clip.mp4"),)]
    assert ShrinkDatabase(str(here)).status(str(here / "clip.mp4")) == "done"


def test_new_database_belongs_to_its_directory(tmp_path: Path) -> None:
    """A database created by this release names its directory; nothing to do then.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    database = ShrinkDatabase(str(tmp_path))
    assert database.own() is None and database.owner() is None and database.links() == 0
    database.ensure()
    assert database.owner() == str(tmp_path) and database.own() is None
    os.remove(database.path)
    make_file(Path(database.path), b"")                     # empty file: no table yet
    assert database.owner() is None


def test_shrink_run_repairs_and_encodes_the_hidden_video(tmp_path: Path) -> None:
    """A shrink run splits the shared file and encodes the video it had hidden.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    _a, b = shared_pair(tmp_path)
    shrinker, encoder = build(tmp_path)
    assert shrinker.run() == 0
    assert "same.mp4" in encoder.calls and os.stat(b / ShrinkDatabase.NAME).st_nlink == 1
    assert ShrinkDatabase(str(b)).status(str(b / "same.mp4")) == "done"


def test_review_mode_leaves_shared_databases_alone(tmp_path: Path) -> None:
    """Review mode (keep copies) changes no database, also not a shared one.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    _a, b = shared_pair(tmp_path)
    shrinker, _encoder = build(tmp_path, ShrinkOptions(keep_copies=True))
    shrinker.run()
    assert os.stat(b / ShrinkDatabase.NAME).st_nlink == 2


def test_db_check_reports_then_fixes(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """``db-check`` reports (exit 1), ``--fix`` repairs, a second check is clean.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    a, b = shared_pair(tmp_path)
    make_file(tmp_path / "c/d/alone.mp4")
    root = str(tmp_path / "c")
    assert main(["db-check", root]) == 1
    out = capsys.readouterr().out + capsys.readouterr().err
    assert "shared database files: 1 (directories sharing them: 2)" in out
    assert "videos here that counted as shrunk only because of another directory: 1" in out
    assert "to repair: mediatools db-check --fix" in out
    assert os.stat(a / ShrinkDatabase.NAME).st_nlink == 2                     # report only
    assert main(["db-check", "--fix", root]) == 0
    assert "repaired: 2 database(s)" in capsys.readouterr().out
    assert os.stat(b / ShrinkDatabase.NAME).st_nlink == 1
    assert main(["db-check", root]) == 0
    assert "shared database files: 0 (directories sharing them: -)" in capsys.readouterr().out


def test_db_check_progress_and_vanished_database(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                                 caplog: pytest.LogCaptureFixture) -> None:
    """Progress lines appear; a database that vanished meanwhile is skipped.

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Attribute patching (fixture).
        caplog: Log capture (fixture).
    """
    for name in ("x", "y"):
        os.makedirs(tmp_path / name)
        ShrinkDatabase(str(tmp_path / name)).ensure()
    monkeypatch.setattr(DatabaseCommand, "PROGRESS_EVERY", 1)
    command = DatabaseCommand(lambda path: path)
    with caplog.at_level(logging.INFO):
        totals = command.inspect([str(tmp_path / "x"), str(tmp_path / "y"), str(tmp_path / "gone")],
                                 LOG, fix=True)
    assert "… 2 of 3 databases checked" in caplog.text
    assert totals["repaired"] == 0 and not totals["groups"]


def test_database_of_an_older_tool_without_failures_table(tmp_path: Path) -> None:
    """A shared file of an older tool (only the files table) is split and cleaned too.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    a, b = tmp_path / "a", tmp_path / "b"
    make_file(a / "v.mp4", b"v" * 10)
    make_file(b / "w.mp4", b"w" * 10)
    with contextlib.closing(sqlite3.connect(a / ShrinkDatabase.NAME)) as conn:
        with conn:
            conn.execute(ShrinkDatabase.SCHEMA)
            conn.execute("INSERT INTO files VALUES (?, 10, '')", (str(a / "v.mp4"),))
    os.link(a / ShrinkDatabase.NAME, b / ShrinkDatabase.NAME)
    assert ShrinkDatabase(str(b)).own() == {"links": 2, "files": 1, "failures": 0, "hidden": 0}
    assert ShrinkDatabase(str(a)).own() == {"links": 1, "files": 0, "failures": 0, "hidden": 0}
    assert table(a, "SELECT path FROM files") == [(str(a / "v.mp4"),)]
    assert table(b, "SELECT path FROM files") == []
