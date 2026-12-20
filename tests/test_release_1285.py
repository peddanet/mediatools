"""Release 1.28.5: accept replaces every further name, explains what stays; accept and reject per set."""
import logging
import os
import sqlite3
import tkinter as tk
from pathlib import Path

import pytest

from test_gui_tk import fixture_root  # noqa: F401  pylint: disable=unused-import
from test_release_1280 import collection, converted, status
from test_release_1281 import GIF, FakeConsole, remember, wait
from mediatools.cli import Cli
from mediatools.core.config import Config
from mediatools.core.prompt import Prompt
from mediatools.gifs.command import GifCommand
from mediatools.gifs.committer import GifCommitter
from mediatools.gifs.origin import OriginFinder
from mediatools.gifs.records import GifRecords
from mediatools.gifs.rejecter import GifRejecter
from mediatools.gifs.reviewjobs import JobResults, ReviewJobs
from mediatools.gui.catalog import CommandCatalog
from mediatools.gui.reviewpanel import ReviewPanel
from mediatools.shrink.jobregistry import JobEntry
from mediatools.shrink.jobspec import JobSpec

LOG = logging.getLogger("t")


def medias_folder(folder: Path) -> None:
    """Make a folder look like one of a downloader with a ``medias`` table.

    Args:
        folder: The folder (created).
    """
    folder.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(folder / "dl.db") as conn:
        conn.execute("CREATE TABLE medias (filename TEXT, downloaded INTEGER)")
    conn.close()


def test_video_target_chooses_a_free_name(tmp_path: Path) -> None:
    """x.mp4, else x.webp.mp4, else x.webp~2.mp4; a name that is already the video is taken as it is.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    video = tmp_path / "v.mp4"
    video.write_bytes(b"v")
    key = (os.stat(video).st_dev, os.stat(video).st_ino)
    other = str(tmp_path / "x.webp")
    assert GifCommitter.video_target(other, key) == (str(tmp_path / "x.mp4"), False)
    (tmp_path / "x.mp4").write_bytes(b"another")
    assert GifCommitter.video_target(other, key) == (other + ".mp4", True)
    (tmp_path / "x.webp.mp4").write_bytes(b"another")
    assert GifCommitter.video_target(other, key) == (other + "~2.mp4", True)
    os.link(video, tmp_path / "x.webp~2.mp4")
    assert GifCommitter.video_target(other, key) == (other + "~2.mp4", True)
    os.remove(tmp_path / "x.mp4")
    os.link(video, tmp_path / "x.mp4")
    assert GifCommitter.video_target(other, key) == (str(tmp_path / "x.mp4"), False)
    for number in range(2, 1000):
        (tmp_path / f"y.gif~{number}.mp4").write_bytes(b"o")
    for name in ("y.mp4", "y.gif.mp4"):
        (tmp_path / name).write_bytes(b"o")
    with pytest.raises(FileExistsError):
        GifCommitter.video_target(str(tmp_path / "y.gif"), key)


def test_check_names_the_reason(tmp_path: Path) -> None:
    """Each reason why a GIF may not go is told apart.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    gif, video = tmp_path / "a.gif", tmp_path / "a.mp4"
    gif.write_bytes(b"g" * 10)
    video.write_bytes(b"v")

    def step(**change) -> dict:
        """Build a step for a.gif.

        Args:
            **change: Keys to replace.

        Returns:
            The step.
        """
        base = {"names": [{"gif": str(gif), "video": str(video), "kind": OriginFinder.PLAIN}], "size": 10,
                "sha256": GifRecords.sha256(str(gif)), "others": []}
        base.update(change)
        return base

    check = GifCommitter.check
    assert check(step(), GifRecords.sha256) == "" and GifCommitter.unchanged(step(), GifRecords.sha256)
    assert check(step(size=9), GifRecords.sha256) == "GIF changed since conversion (size)"
    assert check(step(sha256="0"), GifRecords.sha256) == "GIF changed since conversion (content)"
    missing = {"gif": str(tmp_path / "b.gif"), "video": str(video), "kind": OriginFinder.PLAIN}
    assert check(step(names=[missing]), GifRecords.sha256) == "GIF gone"
    assert check(step(names=[step()["names"][0], missing]), GifRecords.sha256).startswith("a name of the GIF")
    (tmp_path / "c.gif").write_bytes(b"g" * 10)
    alien = {"gif": str(tmp_path / "c.gif"), "video": str(video), "kind": OriginFinder.PLAIN}
    assert check(step(names=[step()["names"][0], alien]), GifRecords.sha256) == \
        "a name of the GIF is no longer the same file"
    (tmp_path / "c.mp4").write_bytes(b"x")
    os.remove(tmp_path / "c.gif")
    os.link(gif, tmp_path / "c.gif")
    linked = {"gif": str(tmp_path / "c.gif"), "video": str(tmp_path / "c.mp4"), "kind": OriginFinder.PLAIN}
    assert check(step(names=[step()["names"][0], linked]), GifRecords.sha256) == \
        "an .mp4 name is no longer the converted video"
    video.unlink()
    assert check(step(), GifRecords.sha256) == "video missing"


def test_apply_reports_errors_and_missed(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """An error while removing is counted and handed to ``missed`` with its reason.

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Patcher (fixture).
    """
    gif = converted(tmp_path, "a.gif")
    step = {"names": [{"gif": str(gif), "video": str(tmp_path / "a.mp4"), "kind": OriginFinder.PLAIN}],
            "size": gif.stat().st_size, "sha256": GifRecords.sha256(str(gif)), "others": []}

    def refuse(path: str) -> None:
        """Fail like a read-only folder.

        Args:
            path: Ignored.

        Raises:
            PermissionError: Always.
        """
        raise PermissionError(13, "Permission denied", path)

    monkeypatch.setattr(os, "remove", refuse)
    missed: list = []
    result = GifCommitter(LOG).apply([step], GifRecords.sha256, lambda s: None,          # type: ignore[list-item]
                                     missed=lambda path, why: missed.append((path, why)))
    assert result["error"] == 1 and missed == [(str(gif), "error: Permission denied")]


def test_accept_whole_job_explains_what_stays(tmp_path: Path, caplog: pytest.LogCaptureFixture) -> None:
    """The plan and the result name every GIF that stays with its reason; a report lists them.

    Args:
        tmp_path: Temporary directory (fixture).
        caplog: Log capture (fixture).
    """
    root = collection(tmp_path)
    (root / "b").mkdir()
    (root / "b" / "x.mp4").write_bytes(b"another file")
    gif = converted(root / "a", "x.gif")
    os.link(gif, root / "b" / "x.webp")
    changed = converted(root / "c", "y.gif", b"GIF89a-yy")
    changed.write_bytes(b"GIF89a-zz")
    medias_folder(root / "dl" / "unit")                   # a direct subfolder's database counts for its parent
    converted(root / "dl" / "unit", "z.gif", b"GIF89a-mm")
    (root / "t").mkdir()
    (root / "t" / "t.gif").write_bytes(b"GIF89a-t")
    GifRecords(str(root / "t")).put("t.gif", size=8, status="taken", reason="taken")
    command = GifCommand(str)
    with caplog.at_level(logging.INFO):
        assert command.commit(str(root), command.scan(str(root), 0, LOG), LOG, Prompt(assume_yes=True)) == 0
    text = "\n".join(caplog.messages)
    assert "will NOT be removed: 2 GIF(s), by reason:" in text
    assert "left alone by design: folder of a downloader with a medias table" in text
    assert "not converted (taken)" in text
    assert "RESULT: 1 of 2 GIF file(s) accepted" in text and "NOT DONE: 3 GIF(s), by reason:" in text
    assert "GIF changed since conversion (content)" in text
    report = next(Path(m.split(": ", 1)[1]) for m in caplog.messages if "every GIF with its reason" in m)
    lines = report.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3 and f"GIF changed since conversion (content)\t{changed}" in lines
    assert oct(report.stat().st_mode & 0o777) == "0o600"
    assert not gif.exists() and (root / "b" / "x.webp.mp4").exists() and status(gif) == "committed"


def test_accept_selected_gifs(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """``--accept-gif`` takes only the named GIFs; others named are explained; outside the tree stops.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    root = collection(tmp_path)
    first = converted(root / "a", "x.gif")
    second = converted(root / "a", "y.gif", b"GIF89a-yy")
    rejected = converted(root / "r", "r.gif", b"GIF89a-rr")
    other = root / "r2" / "r.gif"
    other.parent.mkdir()
    os.link(rejected, other)
    GifRecords(str(other.parent)).put("r.gif", size=9, status="rejected")
    cli = Cli()
    assert cli.main(["shrink", str(root), "--media", "gif", "--accept-gif", str(first), "--yes"]) == 0
    assert not first.exists() and second.exists() and status(second) == "converted"
    capsys.readouterr()
    assert cli.main(["shrink", str(root), "--media", "gif", "--accept-gif", str(rejected),
                     "--accept-gif", str(root / "none.gif"), "--yes"]) == 1
    text = capsys.readouterr().out
    assert "rejected under another name of the same data - finish it with Reject" in text
    assert "not a GIF of this job (gone, or smaller than the job's --min-size)" in text
    assert "nothing to accept" in text and rejected.exists()
    assert cli.main(["shrink", str(root / "a"), "--media", "gif", "--accept-gif", str(rejected), "--yes"]) == 2
    assert "outside the searched tree" in capsys.readouterr().out
    assert cli.parser.parse_args(["shrink", "--media", "gif", "--accept-gif", "a.gif", "--accept-gif", "b.gif"]
                                 ).accept_gif == ["a.gif", "b.gif"]


def test_not_waiting_reasons() -> None:
    """The reasons for GIFs of the scan that accept does not take."""
    def item(status_: str | None, kind: str = OriginFinder.PLAIN, other: str | None = None) -> dict:
        """Build a scan item.

        Args:
            status_: Status of the deciding row.
            kind: Origin.
            other: Status of a second name.

        Returns:
            The item.
        """
        row = {"status": status_} if status_ else None
        names = [{"path": "a", "kind": kind, "row": row}]
        if other:
            names.append({"path": "b", "kind": kind, "row": {"status": other}})
        return {"path": "a", "size": 1, "kind": kind, "row": row, "names": names}

    reason = GifCommand.not_waiting
    assert reason(item("converted")) == ""                                         # type: ignore[arg-type]
    assert reason(item("converted", OriginFinder.MEDIAS)).startswith("left alone")  # type: ignore[arg-type]
    assert reason(item("rejected")) == "rejected"                                  # type: ignore[arg-type]
    assert reason(item("rejected", other="converted")).startswith("rejected under")  # type: ignore[arg-type]
    assert reason(item(None)) == reason(item("committed")) == "not converted"     # type: ignore[arg-type]
    assert reason(item("failed")) == "not converted (failed)"                      # type: ignore[arg-type]


def test_reject_all(tmp_path: Path) -> None:
    """``--reject-all`` rejects every converted GIF below the job folder from --min-size on.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    root = collection(tmp_path)
    big = converted(root / "a", "x.gif", b"GIF89a" + b"x" * 2000)
    small = converted(root / "a", "s.gif")
    outside = converted(root / "b", "o.gif", b"GIF89a-other" + b"o" * 2000)
    medias_folder(root / "a" / "dl" / "unit")
    left = converted(root / "a" / "dl" / "unit", "m.gif", b"GIF89a-m" + b"m" * 2000)
    cli = Cli()
    assert cli.main(["shrink", str(root / "a"), "--media", "gif", "--reject-all", "--min-size", "1K",
                     "--yes"]) == 0
    assert status(big) == "rejected" and not (root / "a" / "x.mp4").exists()
    assert status(small) == status(outside) == status(left) == "converted"
    assert cli.main(["shrink", str(root / "a"), "--media", "gif", "--reject-all", "--accept"]) == 2
    assert cli.main(["shrink", str(root / "a"), "--media", "gif", "--reject-all", "--reject", str(small)]) == 2
    rejecter = GifRejecter(GifCommand(str), LOG)
    assert rejecter.reject_all(str(root), str(root / "nothing"), 0, Prompt(assume_yes=True)) == 0


def test_job_description_and_counts(tmp_path: Path) -> None:
    """A job says what it does and what it did; video and missing jobs too.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    pics = tmp_path / "pics"
    converted(pics / "a", "x.gif")
    GifRecords(str(pics / "a")).put("t.gif", size=12, status="taken")
    GifRecords(str(pics / "a")).put("g.gif", size=12, status="committed")
    GifRecords(str(pics / "a")).put("q.gif", size=12, status="oddity")
    remember(pics, GIF, min_size=5)
    remember(tmp_path / "videos", {"crf": 28}, ext=".mp4")
    remember(tmp_path / "gone", GIF)
    reader = ReviewJobs(Config().db_name())
    items = {os.path.basename(item.entry.spec.root): reader.load(item) for item in reader.jobs()}
    text = items["pics"].describe()
    assert "--media gif --min-size 5" in text and "from 5" in text
    assert "1 converted, waiting for accept or reject" in text and "1 accepted (GIF removed)" in text
    assert "1 not converted: an x.mp4 exists that is not this GIF's video (other time or pictures)" in text
    assert "1 oddity" in text
    assert "Video job" in items["videos"].describe() and "nothing to accept" in items["videos"].describe()
    assert "does not exist any more" in items["gone"].describe()
    empty = JobResults(JobEntry(JobSpec(str(pics)), {"media": "gif"}), loaded=True, left_alone=2)
    assert "none recorded yet" in empty.describe() and "Nothing waits for accept" in empty.describe()
    assert "2 converted GIF(s) lie in folders of a downloader" in empty.describe()
    assert "of any size" in empty.describe()


def test_panel_accept_and_reject_sets(root: tk.Tk, tmp_path: Path) -> None:
    """Selected (with folder rows), folder (that folder only) and job, for accept and for reject.

    Args:
        root: Main window (fixture).
        tmp_path: Temporary directory (fixture).
    """
    pics = tmp_path / "pics"
    first = converted(pics, "a.gif")
    second = converted(pics / "sub", "b.gif", b"GIF89a-b")
    third = converted(pics / "sub", "c.gif", b"GIF89a-c")
    remember(pics, GIF)
    console = FakeConsole()
    panel = ReviewPanel(root, console=console)  # type: ignore[arg-type]
    assert not panel.reject_job() and not panel.reject_folder() and not panel.accept_selected()
    panel.start_load()
    wait(root, panel)
    assert "GIF job: animated GIFs of any size" in panel.about.get()
    base = ["shrink", str(pics), "--media", "gif"]
    panel.tree.selection_set(("d:" + str(pics / "sub"), "f:" + str(first), "f:" + str(second)))
    assert panel.selected_set() == [str(first), str(second), str(third)]          # list order
    assert panel.accept_selected() and panel.reject()
    panel.tree.selection_set("f:" + str(second))
    assert panel.accept_folder() and panel.reject_folder()
    assert panel.accept_job() and panel.reject_job()
    every = ["--accept-gif", str(first), "--accept-gif", str(second), "--accept-gif", str(third)]
    assert console.runs == [base + every, base + [w.replace("--accept-gif", "--reject") for w in every],
                            base + ["--accept-gif", str(second), "--accept-gif", str(third)],
                            base + ["--reject", str(second), "--reject", str(third)],
                            base + ["--accept"], base + ["--reject-all"]]
    setattr(panel, "ARGV_LIMIT", 10)
    assert not panel.accept_folder() and "too many for one command line" in panel.message.get()
    assert panel.folder_files(str(tmp_path / "elsewhere")) == []


def test_new_options_not_in_the_job_form() -> None:
    """The job dialog offers neither --reject-all nor --accept-gif; the review window has them."""
    spec = CommandCatalog(Cli().parser).command("shrink")
    assert spec.option("--reject-all") is None and spec.option("--accept-gif") is None
    assert spec.option("--accept") is not None
