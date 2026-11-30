"""Release 1.28.2: read-only databases in folders with % # ? in the path; unreadable databases; columns."""
import os
import sqlite3
import time
import tkinter as tk
from pathlib import Path

import pytest

from test_gui_tk import fixture_root  # noqa: F401  pylint: disable=unused-import
from test_release_1280 import converted
from test_release_1281 import GIF, FakeConsole, remember
from mediatools.core.config import Config
from mediatools.gifs.origin import OriginFinder
from mediatools.gifs.records import GifRecords
from mediatools.gifs.reviewjobs import JobResults, ReviewJobs
from mediatools.gifs.reviewlist import ReviewList
from mediatools.gui.reviewpanel import ReviewPanel
from mediatools.shrink.database import ShrinkDatabase
from mediatools.shrink.jobregistry import JobEntry
from mediatools.shrink.jobspec import JobSpec

MARKED = ["a#b", "c?d", "e%41f", "g%zz", "h 100%"]


@pytest.mark.parametrize("name", MARKED)
def test_records_in_marked_folders(tmp_path: Path, name: str) -> None:
    """The GIF rows of a folder with % # ? in its path are read, and no other file is created.

    Args:
        tmp_path: Temporary directory (fixture).
        name: Folder name with a character that has a meaning in a URI.
    """
    gif = converted(tmp_path / name, "x.gif")
    before = sorted(os.listdir(tmp_path))
    assert GifRecords(str(gif.parent)).all()["x.gif"]["status"] == "converted"
    assert sorted(os.listdir(tmp_path)) == before            # nothing created at a cut-off path
    uri = ShrinkDatabase.readonly_uri(str(gif.parent / "x.db"))
    assert uri.startswith("file:///") and uri.endswith("?mode=ro") and "#" not in uri
    assert uri.count("?") == 1


@pytest.mark.parametrize("name", MARKED)
def test_downloader_found_in_marked_folders(tmp_path: Path, name: str) -> None:
    """A downloader database below a path with % # ? is recognised (accept leaves its GIFs alone).

    Args:
        tmp_path: Temporary directory (fixture).
        name: Folder name with a character that has a meaning in a URI.
    """
    unit = tmp_path / name
    (unit / "Metadata").mkdir(parents=True)
    (unit / "Videos").mkdir()
    conn = sqlite3.connect(unit / "Metadata" / "user_data.db")
    conn.execute("CREATE TABLE medias (filename text, downloaded integer)")
    conn.commit()
    conn.close()
    before = sorted(os.listdir(tmp_path))
    assert OriginFinder(str(tmp_path)).kind(str(unit / "Videos")) == OriginFinder.MEDIAS
    assert sorted(os.listdir(tmp_path)) == before


def test_unreadable_database_is_reported(root: tk.Tk, tmp_path: Path) -> None:
    """A broken folder database no longer ends the load: listed, counted and written to a report.

    Args:
        root: Main window (fixture).
        tmp_path: Temporary directory (fixture).
    """
    pics = tmp_path / "pics"
    converted(pics / "good", "x.gif")
    (pics / "bad").mkdir(parents=True)
    (pics / "bad" / Config().db_name()).write_bytes(b"SQLite format 3\x00" + b"\xff" * 200)
    listing = ReviewList(str(pics), Config().db_name())
    assert [os.path.basename(f.path) for f in listing.load()] == ["good"]
    assert listing.unreadable == [str(pics / "bad")]
    remember(pics, GIF)
    panel = ReviewPanel(root, console=FakeConsole())  # type: ignore[arg-type]
    panel.start_load()
    end = time.monotonic() + 20
    while panel.loading is not None and time.monotonic() < end:
        root.update()
        time.sleep(0.05)
    summary = panel.summary.get()
    assert summary.startswith("1 GIF(s) wait for review in 1 job(s) · 1 folder database(s) could not be read")
    report = summary.split("list: ", 1)[1]
    assert Path(report).read_text(encoding="utf-8") == str(pics / "bad") + "\n"
    assert os.stat(report).st_mode & 0o777 == 0o600
    item = JobResults(JobEntry(JobSpec(str(pics)), {"media": "gif"}))
    assert ReviewJobs.report([item], str(tmp_path / "none.txt")) == 0 and not (tmp_path / "none.txt").exists()


def test_columns_keep_their_width(root: tk.Tk) -> None:
    """No column stretches; both lists scroll sideways.

    Args:
        root: Main window (fixture).
    """
    panel = ReviewPanel(root, console=FakeConsole())  # type: ignore[arg-type]
    for tree in (panel.joblist, panel.tree):
        columns = ("#0", *tree.cget("columns"))
        assert not any(int(tree.column(column, "stretch")) for column in columns)
        assert all(int(tree.column(column, "minwidth")) == 40 for column in columns)
        assert tree.cget("xscrollcommand") and tree.cget("yscrollcommand")
