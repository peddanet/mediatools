"""Release 1.23.1: a remembered GIF job continues as a GIF run, never as a video shrink."""
import json
from pathlib import Path
from types import SimpleNamespace

from test_release_1131 import parse
from mediatools.gui.joblist import JobList
from mediatools.gui.queuelist import QueueList
from mediatools.shrink.jobregistry import JobEntry, JobRegistry
from mediatools.shrink.jobspec import JobSpec

GIF_JOB = {"codec": "AV1 4:2:0 CRF 30", "ext": [".gif"], "jobs": 6, "media": "gif",
           "min_seconds": 0.0, "min_size": 1000000, "newer_than": None,
           "retry_failed": True, "root": "/m/p"}


def gif_entry(tmp_path: Path) -> JobEntry:
    """Read the GIF job back from a shrink log, as the job chooser and the GUI do.

    Args:
        tmp_path: Temporary directory.

    Returns:
        The remembered job.
    """
    log = tmp_path / "shrink.log"
    log.write_text("x INFO shrink job: " + json.dumps(GIF_JOB) + "\n", encoding="utf-8")
    found = JobRegistry.from_log(str(log))
    assert found is not None
    return JobEntry(found[0], found[1])


def test_gif_job_continues_with_media_gif(tmp_path: Path) -> None:
    """The arguments of a remembered GIF job carry --media gif and no video crf.

    Args:
        tmp_path: Temporary directory.
    """
    entry = gif_entry(tmp_path)
    argv = entry.argv()
    assert argv[:4] == ["shrink", "/m/p", "--media", "gif"]
    assert "--crf" not in argv and "--retry-failed" in argv
    again = parse(argv[1:])
    assert again.media == "gif" and again.jobs == 6


def test_gif_job_is_named_by_its_codec(tmp_path: Path) -> None:
    """Job chooser, job list and queue name the GIF codec, not crf 28.

    Args:
        tmp_path: Temporary directory.
    """
    entry = gif_entry(tmp_path)
    assert "AV1 4:2:0 CRF 30" in JobRegistry.line(entry) and "crf" not in JobRegistry.line(entry)
    assert JobList.settings_text(entry.settings) == "AV1 4:2:0 CRF 30, 6 jobs"
    assert JobList.form_values(entry)["media"] == "gif"
    queued = QueueList.spec_of(SimpleNamespace(parse=parse), ["/m/p", "--media", "gif", "--jobs", "6"])
    assert queued is not None and queued[1]["media"] == "gif"
    assert JobList.settings_text(queued[1]) == "GIF to AV1, 6 jobs"


def test_video_job_is_unchanged() -> None:
    """A video job keeps its arguments and its text."""
    entry = JobEntry(JobSpec("/m/c"), {"crf": 24, "preset": "faster", "jobs": 2})
    assert entry.argv() == ["shrink", "/m/c", "--crf", "24", "--preset", "faster", "--jobs", "2"]
    assert JobRegistry.encoding(entry.settings) == "crf 24 faster"
    assert JobList.settings_text(entry.settings) == "crf 24, faster, 2 jobs"
    assert JobList.form_values(entry)["media"] == "video"
