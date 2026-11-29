"""1.18.0: ``mediatools duplicates`` reports exact and likely duplicate videos."""
import logging
import os
from pathlib import Path

import pytest

from conftest import make_file
from mediatools.cli import main
from mediatools.core.durationcache import DurationCache
from mediatools.dupes import DuplicateFinder, HashCache, NameTokens

LOG = logging.getLogger("test")


class FakeProbe:  # pylint: disable=too-few-public-methods
    """Probe double: playing times from a table, keyed by file name."""

    def __init__(self, seconds: dict[str, float]):
        """Store the table.

        Args:
            seconds: Playing time per file name.
        """
        self.seconds = seconds
        self.calls = 0

    def duration(self, path: str) -> float | None:
        """Return the playing time of a file.

        Args:
            path: File.

        Returns:
            Seconds, or None if the name is not in the table.
        """
        self.calls += 1
        return self.seconds.get(os.path.basename(path))


@pytest.mark.parametrize("name, tokens", [
    ("Screen_Recording_20260504_031820_X_1.mp4", {"20260504031820"}),
    ("some title_20260504-031820_X_1.mp4", {"20260504031820"}),
    ("video_1.mp4", set()),
    ("abc 0i5iu42fopu4fvjv0kcrs.mp4", {"0i5iu42fopu4fvjv0kcrs"}),
    ("clip 1679123456789.mp4", {"1679123456789"}),
    ("20260505 final.mp4", set()),
    ("abcdefgh12.mp4", set()),
    ("party2023.mp4", set()),
])
def test_name_tokens(name: str, tokens: set) -> None:
    """IDs, hash fragments and recording time stamps count; words, dates and short numbers do not.

    Args:
        name: File name.
        tokens: Expected tokens.
    """
    assert NameTokens.of(name) == tokens


def test_scan_counts_a_hard_linked_file_once(tmp_path: Path) -> None:
    """Names of one file are no duplicates; tiny and empty files are left out.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    make_file(tmp_path / "a/one.mp4", b"1" * 100)
    os.link(tmp_path / "a/one.mp4", tmp_path / "b.mp4")
    make_file(tmp_path / "small.mp4", b"s" * 5)
    make_file(tmp_path / "empty.mp4", b"")
    make_file(tmp_path / "note.txt", b"t" * 100)
    entries = DuplicateFinder(str(tmp_path), LOG, min_size=10).scan()
    assert len(entries) == 1 and len(entries[0]["names"]) == 2 and entries[0]["links"] == 2


def test_exact_duplicates_and_hash_cache(tmp_path: Path) -> None:
    """Identical files are grouped; equal size alone is not enough; digests are cached.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    big = b"x" * (3 * 1024 * 1024)
    make_file(tmp_path / "a.mp4", big)
    make_file(tmp_path / "copy/a.mp4", big)
    make_file(tmp_path / "middle.mp4", big[:1500000] + b"y" + big[1500001:])    # same head and tail
    make_file(tmp_path / "other.mp4", b"o" * 100)
    make_file(tmp_path / "other2.mp4", b"p" * 100)
    cache = HashCache(str(tmp_path / "cache.tsv"))
    finder = DuplicateFinder(str(tmp_path), LOG, hashes=cache)
    groups = finder.exact(finder.scan())
    assert [sorted(os.path.basename(os.path.dirname(e["path"])) + "/" + os.path.basename(e["path"])
                   for e in g) for g in groups] == [sorted([f"{tmp_path.name}/a.mp4", "copy/a.mp4"])]
    assert finder.hashed == 3 * len(big) and DuplicateFinder.saving(groups[0]) == len(big)
    again = DuplicateFinder(str(tmp_path), LOG, hashes=HashCache(str(tmp_path / "cache.tsv")))
    assert len(again.exact(again.scan())) == 1 and again.hashed == 0


def test_likely_duplicates_by_name_part_and_length(tmp_path: Path) -> None:
    """A shared ID plus the same playing time groups files; other cases do not.

    Args:
        tmp_path: Temporary directory (fixture).
    """
    make_file(tmp_path / "rec_20260504_031820.mp4", b"o" * 1000)
    make_file(tmp_path / "prefix rec_20260504_031820_1.mp4", b"s" * 300)     # shrunk copy
    make_file(tmp_path / "x 20260504_031820 other.mp4", b"z" * 500)          # other length
    make_file(tmp_path / "id ab12cd34ef.mp4", b"i" * 400)
    make_file(tmp_path / "id ab12cd34ef copy.mp4", b"j" * 400)               # length unknown
    make_file(tmp_path / "same 0011223344.mp4", b"q" * 200)
    make_file(tmp_path / "same 0011223344 again.mp4", b"q" * 200)            # identical
    probe = FakeProbe({"rec_20260504_031820.mp4": 10.0, "prefix rec_20260504_031820_1.mp4": 10.4,
                       "x 20260504_031820 other.mp4": 30.0, "id ab12cd34ef.mp4": 5.0,
                       "same 0011223344.mp4": 3.0, "same 0011223344 again.mp4": 3.0})
    durations = DurationCache(str(tmp_path / "d.tsv"))
    finder = DuplicateFinder(str(tmp_path), LOG, probe=probe, durations=durations)  # type: ignore[arg-type]
    entries = finder.scan()
    exact = finder.exact(entries)
    likely = finder.likely(entries, exact)
    assert len(exact) == 1
    assert [sorted(os.path.basename(e["path"]) for e in g) for g in likely] == [
        ["prefix rec_20260504_031820_1.mp4", "rec_20260504_031820.mp4"]]
    assert DuplicateFinder.saving(likely[0]) == 1000
    calls = probe.calls
    cached = DuplicateFinder(str(tmp_path), LOG, probe=probe,  # type: ignore[arg-type]
                             durations=DurationCache(str(tmp_path / "d.tsv")))
    again = cached.scan()
    cached.likely(again, cached.exact(again))
    assert probe.calls - calls == 1                     # only the file without a playing time


def test_common_tokens_are_ignored(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """A token shared by too many files means nothing.

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Attribute patching (fixture).
    """
    monkeypatch.setattr(DuplicateFinder, "MAX_TOKEN_FILES", 2)
    for number in range(3):
        make_file(tmp_path / f"n{number} ab12cd34ef.mp4", bytes([number]) * 50)
    finder = DuplicateFinder(str(tmp_path), LOG, probe=FakeProbe({}))  # type: ignore[arg-type]
    assert not finder.likely(finder.scan(), [])


def test_unreadable_file_is_skipped(tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
                                    caplog: pytest.LogCaptureFixture) -> None:
    """A file that cannot be read is left out; progress is logged.

    Args:
        tmp_path: Temporary directory (fixture).
        monkeypatch: Attribute patching (fixture).
        caplog: Log capture (fixture).
    """
    make_file(tmp_path / "a.mp4", b"a" * 64)
    make_file(tmp_path / "b.mp4", b"a" * 64)
    monkeypatch.setattr(DuplicateFinder, "PROGRESS_SECONDS", 0.0)
    finder = DuplicateFinder(str(tmp_path), LOG)
    entries = finder.scan()
    os.remove(tmp_path / "b.mp4")
    with caplog.at_level(logging.INFO, logger="test"):
        assert not finder.exact(entries)
    assert "compared 2 of 2 files" in caplog.text


def test_command_reports_without_names_on_screen(tmp_path: Path, capsys: pytest.CaptureFixture) -> None:
    """The console shows counts and sizes; the report lists every file.

    Args:
        tmp_path: Temporary directory (fixture).
        capsys: Output capture (fixture).
    """
    root = tmp_path / "videos"
    make_file(root / "secretname.mp4", b"v" * 2_000_000)
    make_file(root / "sub/secretname copy.mp4", b"v" * 2_000_000)
    assert main(["duplicates", str(root), "--exact-only"]) == 0
    out = capsys.readouterr().out
    assert "exact duplicates (identical content): 1 group(s), 2 file(s)" in out
    assert "group 1: 2 files of 2.0, 2.0 MB -> 0.00 GB" in out
    assert "likely duplicates" not in out.split("report with every file")[0]
    assert "secretname" not in out.split("report with every file")[0]
    report = out.split("report with every file: ")[1].split()[0]
    text = Path(report).read_text(encoding="utf-8")
    assert text.startswith("stage\tgroup\tsize_bytes") and text.count("\nexact\t1\t2000000\t") == 2
    assert oct(os.stat(report).st_mode & 0o777) == "0o600"
    assert main(["duplicates", str(root), "--min-size", "0"]) == 0
    assert "likely duplicates (same name ID and playing time): 0 group(s)" in capsys.readouterr().out
