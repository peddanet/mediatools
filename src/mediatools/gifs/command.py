"""The command ``gif``: animated GIFs become AV1 videos."""
from __future__ import annotations

import argparse
import contextlib
import concurrent.futures
import logging
import os
import signal
import stat
import threading
import time
from collections import Counter
from collections.abc import Callable
from typing import NotRequired, TypedDict

from mediatools.core.config import Config
from mediatools.core.datadir import DataDir
from mediatools.core.prompt import Prompt
from mediatools.core.runcontrol import RunControl
from mediatools.core.runlog import RunLog
from mediatools.core.sleepinhibitor import SleepInhibitor
from mediatools.core.walker import TreeWalker
from mediatools.gifs.commitprogress import CommitProgress
from mediatools.gifs.committer import GifCommitter, Step
from mediatools.gifs.converter import GifConverter
from mediatools.gifs.origin import OriginFinder
from mediatools.gifs.records import GifRecords


class Name(TypedDict):
    """One name of a GIF file.

    Keys:
        path: Path of the name.
        kind: Downloader of its folder (``medias``, ``campaign``, ``plain``).
        row: Its row in the folder's ``gifs`` table, or None.
    """

    path: str
    kind: str
    row: dict | None


class Item(TypedDict):
    """One GIF file found by the scan, with all its names (hard links).

    Keys:
        path: First name in walk order; the video is encoded from it.
        size: Size in bytes (counted once).
        kind: ``medias`` if any name lies in such a folder, else ``campaign``
            if any does, else ``plain``.
        row: The row that decides the status: a ``rejected`` row of any
            name, else a ``converted`` or ``committed`` one, else the row of
            the first name.
        names: Every name of the file below the root (``_flat`` excluded).
        video: The video after a conversion in this run (since 1.32.0).
    """

    path: str
    size: int
    kind: str
    row: dict | None
    names: list[Name]
    video: NotRequired[str]


class GifCommand:
    """Runs ``mediatools gif``: report, convert, then remove the GIFs.

    Without options nothing is changed: the command counts the GIFs per
    origin and status and estimates the space a conversion frees.
    ``--convert`` writes ``x.mp4`` next to every ``x.gif`` (the GIF stays);
    ``--commit`` removes the converted GIFs after checking them once more.

    Origins (see :class:`OriginFinder`): GIFs in folders of a downloader
    with a ``medias`` table are left alone (it keeps track by its database
    and there are hardly any GIFs); in folders of a downloader with
    ``campaign`` tables the GIF becomes a symbolic link to the video, so the
    downloader still finds ``x.gif``; everywhere else the GIF is deleted.

    ``--convert`` and ``--commit`` keep the computer from sleeping while
    they run (:class:`SleepInhibitor`, as ``shrink`` does).

    ``--commit PATH`` with a folder inside the collection still looks for
    further names of the GIFs' data (hard links, e.g. in ``_flat``) in the
    whole collection (:meth:`search_root`, since 1.28.0); before, only below
    PATH, so such a name stayed a GIF and the data was not freed.

    A GIF that shows up again after ``--commit`` with the recorded SHA-256
    (a downloader fetched it again) is not converted twice: it is marked
    ``converted`` again, reported, and goes with the next ``--commit``.

    Attributes:
        directory: Validates a directory argument and returns it absolute.
        config: Configuration (collection root, database name).
        data: Data directories (logs, plans).
        converter: Encodes one GIF.
    """

    ESTIMATE = 0.066          # video size / GIF size, mean of the November 2026 comparison
    PROGRESS_SECONDS = 30

    def __init__(self, directory: Callable[[str], str], config: Config | None = None,
                 data: DataDir | None = None, converter: GifConverter | None = None):
        """Store the helpers.

        Args:
            directory: Validates a directory argument (raises on error).
            config: Configuration; read from the default place if None.
            data: Data directories; the default ones if None.
            converter: GIF encoder; the default one if None.
        """
        self.directory = directory
        self.config = config or Config()
        self.data = data or DataDir()
        self.converter = converter or GifConverter()
        self.log = logging.getLogger("mediatools")
        self.flags = {"stop": False, "abort": False}
        self.running: dict[str, float] = {}
        self._lock = threading.Lock()

    @staticmethod
    def add_parser(sub: argparse._SubParsersAction) -> None:
        """Define the subcommand ``gif``.

        Args:
            sub: Sub-parser collection of the main parser.
        """
        cmd = sub.add_parser("gif", help="turn animated GIFs into AV1 videos (x.gif -> x.mp4); without "
                                         "--convert/--commit only a report, nothing is changed")
        cmd.add_argument("path", nargs="?", help="directory (default: [collection] root)")
        cmd.add_argument("--min-size", type=float, default=1.0, metavar="MB",
                         help="leave out GIFs smaller than this (default 1 MB)")
        cmd.add_argument("--convert", action="store_true",
                         help="write x.mp4 next to every x.gif and check it; the GIFs stay")
        cmd.add_argument("--commit", action="store_true",
                         help="remove the converted GIFs (folders of a downloader with campaign "
                              "tables keep x.gif as a link to x.mp4); asks first")
        cmd.add_argument("--jobs", type=int, default=None, metavar="N",
                         help="GIFs encoded at the same time (default: a quarter of the CPU threads)")
        cmd.add_argument("--retry-failed", action="store_true",
                         help="include GIFs whose conversion failed in an earlier run")
        cmd.add_argument("--yes", action="store_true", help="do not ask before --commit")
        cmd.set_defaults(handler=lambda directory, args: GifCommand(directory).run(args))

    def run(self, args: argparse.Namespace) -> int:
        """Run the command.

        Args:
            args: Parsed arguments.

        Returns:
            0 done, 1 if a GIF failed, 2 for wrong options, 3 while a shrink job runs.
        """
        log = RunLog("gif").logger
        if args.convert and args.commit:
            log.error("use --convert and --commit one after the other, not together")
            return 2
        if (args.convert or args.commit) and RunControl("shrink").active_pid():
            log.error("a shrink job is running - stop it first (both use the same databases and the CPU)")
            return 3
        root = self.directory(self.config.require_path("collection", "root", args.path))
        mode = "convert" if args.convert else "commit" if args.commit else "report only, nothing is changed"
        log.info("GIFs below %s - %s", root, mode)
        items = self.scan(root, int(args.min_size * 1e6), log)
        self.report(items, log)
        if not (args.convert or args.commit):
            log.info("nothing was changed; next steps: --convert, check some videos, then --commit")
            return 0
        inhibitor = SleepInhibitor("mediatools gif", log)
        inhibitor.start()
        try:
            if args.convert:
                return self.convert(items, args.jobs, log, args.retry_failed)
            only = getattr(args, "only", None)
            if only:
                stray = [path for path in only
                         if os.path.commonpath([root, os.path.abspath(path)]) != root]
                for path in stray:
                    log.error("outside the searched tree %s - give the job folder as PATH: %s", root, path)
                if stray:
                    return 2
            return self.commit(self.search_root(root), items, log, Prompt(assume_yes=args.yes), only)
        finally:
            inhibitor.stop()

    def search_root(self, root: str) -> str:
        """Return the tree searched for further names of the GIFs' data.

        Args:
            root: Folder of the run.

        Returns:
            The collection folder (``[collection] root``) if ``root`` lies
            inside it, else ``root``.
        """
        collection = self.config.path_value("collection", "root")
        if collection and os.path.commonpath([collection, os.path.abspath(root)]) == collection:
            return collection
        return root

    def records(self, folder: str) -> GifRecords:
        """Records of one folder.

        Args:
            folder: Folder.

        Returns:
            Its :class:`GifRecords` (database name from the configuration).
        """
        return GifRecords(folder, self.config.db_name())

    def scan(self, root: str, min_size: int, log: logging.Logger) -> list[Item]:
        """Find the GIF files with all their names, origin and status.

        Several names of one file (hard links) form one item: the file is
        counted, encoded and removed once.

        Args:
            root: Tree to search.
            min_size: Smallest GIF size in bytes.
            log: Logger.

        Returns:
            Items, largest first.
        """
        origins = OriginFinder(root)
        walker = TreeWalker()
        files: dict[tuple[int, int], Item] = {}
        again = 0
        last = time.monotonic()
        for folder, _dirs, names in walker.walk(root):
            if time.monotonic() - last > self.PROGRESS_SECONDS:
                log.info("  ... still looking: %i GIF file(s) so far", len(files))
                last = time.monotonic()
            gifs = [n for n in names if n.lower().endswith(".gif")]
            if not gifs:
                continue
            records = self.records(folder)
            rows = records.all()
            kind = origins.kind(folder)
            for name in gifs:
                path = os.path.join(folder, name)
                info = os.lstat(path)
                if not stat.S_ISREG(info.st_mode) or info.st_size < min_size:
                    continue
                row = rows.get(name)
                if row and row["status"] == "committed":
                    row = self._returned(records, path, row, log)
                    again += row is not None
                item = files.setdefault((info.st_dev, info.st_ino), {
                    "path": path, "size": info.st_size, "kind": OriginFinder.PLAIN, "row": None, "names": []})
                item["names"].append({"path": path, "kind": kind, "row": row})
        if again:
            log.warning("%i GIF(s) were downloaded again after --commit (same content): marked converted "
                        "again, they go with the next --commit; a downloader fetches converted GIFs", again)
        return self.settle(list(files.values()))

    @staticmethod
    def settle(items: list[Item]) -> list[Item]:
        """Decide kind and status of each file from its names.

        Args:
            items: Items with their names.

        Returns:
            The items, largest first.
        """
        for item in items:
            kinds = {name["kind"] for name in item["names"]}
            item["kind"] = next((k for k in (OriginFinder.MEDIAS, OriginFinder.CAMPAIGN) if k in kinds),
                                OriginFinder.PLAIN)
            rows = [n["row"] for n in item["names"] if n["row"]]
            # a rejected name wins: the data must not go with a converted name of it
            decided = ([r for r in rows if r["status"] == "rejected"]
                       or [r for r in rows if r["status"] in ("converted", "committed")])
            item["row"] = decided[0] if decided else item["names"][0]["row"]
        items.sort(key=lambda item: -item["size"])
        return items

    def _returned(self, records: GifRecords, path: str, row: dict, log: logging.Logger) -> dict | None:
        """Handle a GIF that is back after it was removed.

        Args:
            records: Records of its folder.
            path: GIF path.
            row: Its ``committed`` row.
            log: Logger.

        Returns:
            The row marked ``converted`` again if it is the same GIF and its
            video still exists; None (treat as new) otherwise.
        """
        video = os.path.join(records.directory, row["video"] or "")
        if os.path.getsize(path) == row["size"] and os.path.isfile(video) \
                and records.sha256(path) == row["sha256"]:
            records.set_status(os.path.basename(path), "converted", "downloaded again after commit")
            log.debug("downloaded again after commit: %s", path)
            return {**row, "status": "converted"}
        return None

    def report(self, items: list[Item], log: logging.Logger) -> None:
        """Log counts and sizes per origin and status (no names).

        Args:
            items: Scan result.
            log: Logger.
        """
        labels = {OriginFinder.MEDIAS: "folders of a downloader with a medias table (left alone)",
                  OriginFinder.CAMPAIGN: "folders of a downloader with campaign tables "
                                         "(GIF becomes a link to the video)",
                  OriginFinder.PLAIN: "other folders (GIF is deleted when accepted)"}
        for kind, label in labels.items():
            group = [i for i in items if i["kind"] == kind]
            if not group:
                continue
            status = Counter((i["row"] or {}).get("status") or "new" for i in group)
            log.info("%s: %i GIF file(s), %.1f GB - %s", label, len(group), sum(i["size"] for i in group) / 1e9,
                     ", ".join(f"{name} {count}" for name, count in sorted(status.items())))
        extra = sum(len(i["names"]) - 1 for i in items)
        if extra:
            log.info("  %i further name(s) are hard links of these files: counted once, encoded once, "
                     "each name gets its .mp4 name on the one video", extra)
        todo = [i for i in items if self.pending(i)]
        size = sum(i["size"] for i in todo)
        log.info("to convert: %i GIF file(s), %.1f GB; estimate: about %.1f GB free when accepted "
                 "(videos about %.0f %% of the GIF size, measured on samples)",
                 len(todo), size / 1e9, size * (1 - self.ESTIMATE) / 1e9, self.ESTIMATE * 100)

    @staticmethod
    def pending(item: Item, retry_failed: bool = False) -> bool:
        """Tell whether a GIF still has to be converted.

        Args:
            item: Scan item.
            retry_failed: Also GIFs whose last attempt failed.

        Returns:
            True for new GIFs, for GIFs whose last attempt was made on a file
            of another size, with ``retry_failed`` for failed GIFs, and for
            ``taken`` GIFs whose existing ``x.mp4`` was not checked yet, was
            checked by the frame-count rules of 1.30.0/1.31.0 (since 1.32.0) or is
            gone (since 1.30.0); never for folders of a downloader with a
            ``medias`` table.
        """
        if item["kind"] == OriginFinder.MEDIAS:
            return False
        row = item["row"]
        if row is None:
            return True
        if row["status"] in ("converted", "committed"):
            return False
        if row["size"] != item["size"] or (retry_failed and row["status"] in ("failed", "taken")):
            return True
        if row["status"] == "taken":
            reason = row.get("reason") or ""
            checked = reason.startswith(GifConverter.CHECKED) and not GifConverter.OLD_CHECK.search(reason)
            return not checked or not any(os.path.lexists(GifRecords.video_name(n["path"]))
                                          for n in item["names"])
        return False

    ADOPTED = "adopted: the existing x.mp4 decodes and shows the GIF at its size and playing time"
    """Reason of a ``converted`` row whose video existed before (since 1.30.0)."""

    HOW = {"adopted": ADOPTED,
           "replaced": "replaced: the existing x.mp4 did not decode; the conversion took its name",
           "own": "own name: the existing x.mp4 has another size and stays; the video has a free name"}
    """Reason of a ``converted`` row by how its video came about (since 1.32.0)."""

    @staticmethod
    def existing_video(item: Item) -> tuple[str, str]:
        """Find the ``x.mp4`` that already exists for a GIF file (since 1.30.0).

        Args:
            item: Scan item.

        Returns:
            ``("", "")`` if no name has its ``.mp4`` name yet; ``(video, "")``
            if every existing ``.mp4`` name is one regular file other than
            the GIF (a candidate for :meth:`GifConverter.adopt`); else
            ``("", reason)`` with a ``taken: checked, ...`` reason.
        """
        found = [GifRecords.video_name(n["path"]) for n in item["names"]
                 if os.path.lexists(GifRecords.video_name(n["path"]))]
        if not found:
            return "", ""
        infos = [os.lstat(path) for path in found]
        if not all(stat.S_ISREG(info.st_mode) for info in infos):
            return "", f"{GifConverter.CHECKED}, an x.mp4 is not a regular file (link or folder)"
        if len({(info.st_dev, info.st_ino) for info in infos}) > 1:
            return "", f"{GifConverter.CHECKED}, the .mp4 names of this GIF's names are different files"
        gif = os.stat(item["path"])
        if (infos[0].st_dev, infos[0].st_ino) == (gif.st_dev, gif.st_ino):
            return "", f"{GifConverter.CHECKED}, the x.mp4 is another name of the GIF itself"
        return found[0], ""

    def link_names(self, item: Item, video: str) -> dict[str, str]:
        """Give every name of a GIF file a hard link of the video.

        Each name gets its ``x.mp4``; if that name is another file, the first
        free one of ``x~2.mp4``, ``x~3.mp4`` ... (since 1.32.0; before, such a
        name was left without its video).

        Args:
            item: Scan item.
            video: The video.

        Returns:
            Video name by GIF name.
        """
        info = os.stat(video)
        names = {}
        for name in item["names"]:
            target = GifRecords.free_video_name(name["path"], (info.st_dev, info.st_ino))
            if not os.path.lexists(target):
                os.link(video, target)
            names[name["path"]] = target
        return names

    @staticmethod
    def drop_broken(item: Item, broken: tuple[int, int]) -> None:
        """Delete the ``x.mp4`` names of a GIF file that are names of a broken video (since 1.32.0).

        Args:
            item: Scan item.
            broken: Device and inode of the broken video.
        """
        for name in item["names"]:
            target = GifRecords.video_name(name["path"])
            with contextlib.suppress(FileNotFoundError):
                info = os.lstat(target)
                if (info.st_dev, info.st_ino) == broken:
                    os.remove(target)

    def record_all(self, item: Item, videos: dict[str, str] | None = None, **values) -> None:
        """Write the same row for every name of a GIF file.

        Args:
            item: Scan item.
            videos: Video name by GIF name (:meth:`link_names`), or None.
            **values: Row values; a true ``video`` becomes each name's video
                name (from ``videos``, else ``x.mp4``).
        """
        for name in item["names"]:
            folder, base = os.path.split(name["path"])
            row = dict(values)
            if row.get("video"):
                row["video"] = os.path.basename((videos or {}).get(name["path"])
                                                or GifRecords.video_name(base))
            self.records(folder).put(base, **row)

    def _convert_one(self, item: Item) -> tuple[Item, str, str]:
        """Convert one GIF file once and give every name its ``.mp4`` name.

        Args:
            item: Scan item.

        Returns:
            ``(item, status, reason)``.
        """
        if self.flags["stop"]:
            return item, "not started", ""
        with self._lock:
            self.running[item["path"]] = time.monotonic()
        try:
            return self._convert_item(item)
        finally:
            with self._lock:
                self.running.pop(item["path"], None)

    def _convert_item(self, item: Item) -> tuple[Item, str, str]:
        """Convert one GIF file (body of :meth:`_convert_one`).

        Args:
            item: Scan item.

        Returns:
            ``(item, status, reason)``; ``interrupted`` is not recorded.
        """
        video, reason = self.existing_video(item)
        if reason:
            self.record_all(item, size=item["size"], status="taken", reason=reason)
            return item, "taken", reason
        digest = GifRecords.sha256(item["path"])
        broken = os.stat(video) if video else None
        if video:                                    # an existing x.mp4: adopt, replace or own name (1.32.0)
            ok, reason, video, how = self.converter.make(item["path"], video)
        else:
            video, how = GifRecords.video_name(item["path"]), "converted"
            ok, reason = self.converter.convert(item["path"], video)
        if not ok:
            status = reason.split(":", 1)[0]
            if status == "interrupted":
                return item, status, reason
            self.record_all(item, size=item["size"], sha256=digest, status=status, reason=reason)
            return item, status, reason
        if how == "replaced" and broken is not None:
            self.drop_broken(item, (broken.st_dev, broken.st_ino))
        videos = self.link_names(item, video)
        item["video"] = video
        self.record_all(item, videos, size=item["size"], sha256=digest, video=True,
                        video_size=os.path.getsize(video), status="converted", reason=self.HOW.get(how))
        return item, "converted", ""

    def on_signal(self, signum: int, _frame: object = None) -> None:
        """First Ctrl+C: stop after the running GIFs; second Ctrl+C, SIGTERM, SIGHUP: abort them.

        Same contract as ``shrink``. Only flags are set and ffmpeg is told
        to stop; an aborted GIF is not recorded and is tried again next time.

        Args:
            signum: Number of the received signal.
        """
        if signum != signal.SIGINT or self.flags["stop"]:
            self.flags["stop"] = self.flags["abort"] = True
            self.log.warning("aborting the running GIF(s) now - nothing is recorded for them, "
                             "they are converted next time")
            self.converter.abort()
            return
        self.flags["stop"] = True
        self.log.warning("stopping after the running GIF(s) (press Ctrl+C again to abort them)")

    def _progress(self, done: int, total: int, done_bytes: int, total_bytes: int, saved: int,
                  start: float) -> None:
        """Log one progress line with the files in work.

        Args:
            done: Files finished in this run.
            total: Files of this run.
            done_bytes: Bytes finished in this run.
            total_bytes: Bytes of this run.
            saved: Bytes saved in this run.
            start: Start of this run (monotonic).
        """
        elapsed = max(time.monotonic() - start, 1e-6)
        left = (total_bytes - done_bytes) / max(done_bytes / elapsed, 1) / 60
        with self._lock:
            now = sorted(self.running, key=self.running.__getitem__)
        names = ", ".join(os.path.basename(p) for p in now[:3]) + (f" (+{len(now) - 3})" if len(now) > 3 else "")
        self.log.info("  [%i/%i] %.1f of %.1f GB, saved %.1f GB, about %.0f min left - now: %s", done, total,
                      done_bytes / 1e9, total_bytes / 1e9, saved / 1e9, left, names or "-")

    def announce(self, items: list[Item], retry_failed: bool, log: logging.Logger) -> list[Item]:
        """Report earlier runs and pick the GIFs of this run.

        Args:
            items: Scan result.
            retry_failed: Also GIFs whose last attempt failed.
            log: Logger.

        Returns:
            The GIFs to convert now.
        """
        earlier = [i for i in items if i["row"] and i["row"]["status"] in ("converted", "committed")]
        if earlier:
            log.info("resuming: %i GIF file(s), %.1f GB, converted in earlier runs - skipped",
                     len(earlier), sum(i["size"] for i in earlier) / 1e9)
        failed = sum(1 for i in items if i["row"] and i["row"]["status"] == "failed"
                     and not self.pending(i, retry_failed))
        if failed:
            log.info("%i GIF file(s) failed in an earlier run and are skipped (--retry-failed tries them again)",
                     failed)
        return [i for i in items if self.pending(i, retry_failed)]

    def _account(self, result: tuple[Item, str, str], tally: Counter, log: logging.Logger) -> None:
        """Count and log one finished GIF.

        Args:
            result: ``(item, status, reason)`` from :meth:`_convert_one`.
            tally: Counts per status plus ``done``, ``bytes`` and ``saved``.
            log: Logger.
        """
        item, status, reason = result
        tally[status] += 1
        if status == "not started":
            return
        tally["done"] += 1
        tally["bytes"] += item["size"]
        name = os.path.basename(item["path"])
        if status == "converted":
            after = os.path.getsize(item.get("video") or GifRecords.video_name(item["path"]))
            tally["saved"] += item["size"] - after
            log.info("  done %s: %.1f MB -> %.1f MB", name, item["size"] / 1e6, after / 1e6)
        elif status in ("failed", "interrupted"):
            log.warning("%s: %s - %s", status, item["path"], reason)
        else:
            log.info("  %s %s: %s", status, name, reason)

    def convert(self, items: list[Item], jobs: int | None, log: logging.Logger,
                retry_failed: bool = False) -> int:
        """Convert the pending GIFs, several at a time, with the shrink signal contract.

        Args:
            items: Scan result.
            jobs: Parallel encodes; None or 0 = a quarter of the CPU threads.
            log: Logger.
            retry_failed: Also GIFs whose last attempt failed.

        Returns:
            0, 1 if a GIF failed, 130 if stopped by Ctrl+C or a signal.
        """
        todo = self.announce(items, retry_failed, log)
        if not todo:
            log.info("nothing to convert")
            return 0
        jobs = jobs or max(1, (os.cpu_count() or 4) // 4)
        total = sum(i["size"] for i in todo)
        log.info("converting %i GIF(s), %.1f GB, %i at a time, %s; largest first; Ctrl+C stops after the "
                 "running GIFs, twice aborts them", len(todo), total / 1e9, jobs, self.converter.LABEL)
        self.log, self.flags, self.running = log, {"stop": False, "abort": False}, {}
        handlers = {sig: signal.signal(sig, self.on_signal) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
        tally: Counter = Counter()
        start = last = time.monotonic()
        pool = concurrent.futures.ThreadPoolExecutor(max_workers=jobs)
        try:
            pending = {pool.submit(self._convert_one, item) for item in todo}
            while pending:
                finished, pending = concurrent.futures.wait(pending, timeout=self.PROGRESS_SECONDS,
                                                            return_when=concurrent.futures.FIRST_COMPLETED)
                for future in finished:
                    self._account(future.result(), tally, log)
                if self.flags["stop"]:
                    for future in pending:
                        future.cancel()
                if time.monotonic() - last >= self.PROGRESS_SECONDS:
                    self._progress(tally["done"], len(todo), tally["bytes"], total, tally["saved"], start)
                    last = time.monotonic()
        finally:
            pool.shutdown(wait=True, cancel_futures=True)
            for sig, handler in handlers.items():
                signal.signal(sig, handler)
        summary = {k: v for k, v in tally.items() if k not in ("not started", "done", "bytes", "saved")}
        log.info("done in %.0f min: %s; %.1f GB will be free after --commit", (time.monotonic() - start) / 60,
                 ", ".join(f"{name} {count}" for name, count in sorted(summary.items())), tally["saved"] / 1e9)
        if self.flags["stop"]:
            log.warning("stopped by the user: %i GIF file(s) left - the next --convert continues",
                        len(todo) - tally["done"])
            return 130
        log.info("check some videos, then: mediatools gif --commit")
        return 1 if tally["failed"] else 0

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments,too-many-locals
    def commit(self, root: str, items: list[Item], log: logging.Logger, prompt: Prompt,
               only: list[str] | None = None) -> int:
        """Remove the converted GIFs after a final check.

        Before the question the plan names everything that will happen and
        everything that will not, with the reason (since 1.28.5); after the
        run a result block lists the GIFs that stayed by reason, and a report
        file names each of them (``<state>/reports/accept-not-done_*.txt``).

        Args:
            root: Tree (searched for further names of the GIFs' data).
            items: Scan result.
            log: Logger.
            prompt: Asks for confirmation.
            only: Accept only these GIFs (any of their names; since 1.28.5),
                or None for every converted GIF of the scan.

        Returns:
            0 done or declined, 1 if a GIF could not be removed or a named
            GIF was not waiting for accept.
        """
        wanted = {os.path.abspath(path) for path in only} if only else None
        missed: list[tuple[str, str]] = []
        steps: list[Step] = []
        for item in items:
            if wanted is not None and not {name["path"] for name in item["names"]} & wanted:
                continue
            reason = self.not_waiting(item)
            if reason:
                if wanted is not None or reason != "not converted":
                    missed.append((item["path"], reason))
                continue
            row = item["row"] or {}
            steps.append({"names": [{"gif": n["path"], "video": GifRecords.video_of(n["path"], n["row"]),
                                     "kind": n["kind"]} for n in item["names"]],
                          "size": row["size"], "sha256": row["sha256"], "others": []})
        if wanted is not None:
            found = {name["path"] for item in items for name in item["names"]}
            missed += [(path, "not a GIF of this job (gone, or smaller than the job's --min-size)")
                       for path in sorted(wanted - found)]
        committer = GifCommitter(log)
        committer.other_names(root, steps, log)
        names = [n for s in steps for n in s["names"]]
        links = sum(1 for n in names if n["kind"] == OriginFinder.CAMPAIGN)
        others = [o for s in steps for o in s["others"]]
        renamed = self.renamed(steps)
        log.info("plan: %i GIF file(s), %.1f GB, %i name(s): %i deleted, %i replaced by a link to the video; "
                 "%i further name(s) of their data (hard links, e.g. _flat) are replaced by a name of the video",
                 len(steps), sum(s["size"] for s in steps) / 1e9, len(names), len(names) - links, links, len(others))
        if renamed:
            log.info("  %i of these further names get the name '<name>.mp4' (e.g. x.webp.mp4): their plain "
                     ".mp4 name belongs to another file", renamed)
        self.explain("will NOT be removed", missed, log)
        if not steps:
            log.info("nothing to accept")
            self.not_done(missed, log)
            return 1 if wanted is not None and missed else 0
        plan = self.data.file("plans", "gif-commit", ".json")
        committer.write(plan, steps)
        log.info("plan stored: %s", plan)
        log.info("the GIFs cannot be restored by mediatools afterwards - only from a backup")
        if not prompt.yes_no(f"Remove {len(steps)} GIF(s)?"):
            log.info("nothing was changed")
            return 0

        def record(step: Step) -> None:
            """Mark every name of one GIF file as committed.

            Args:
                step: Finished step.
            """
            for name in step["names"]:
                folder, base = os.path.split(name["gif"])
                self.records(folder).set_status(base, "committed")

        log.info("checking and removing %i GIF(s), %.1f GB to read (a progress line every %.0f s)",
                 len(steps), sum(s["size"] or 0 for s in steps) / 1e9, CommitProgress.INTERVAL)
        result = committer.apply(steps, GifRecords.sha256, record,
                                 CommitProgress(log, len(steps), sum(s["size"] or 0 for s in steps)),
                                 lambda path, why: missed.append((path, why)))
        log.info("=" * 70)
        log.info("RESULT: %i of %i GIF file(s) accepted, %.1f GB freed", len(steps) - result["skipped"]
                 - result["error"], len(steps), result["freed"] / 1e9)
        log.info("  %i name(s) deleted, %i replaced by a link to the video, %i further name(s) replaced by a "
                 "name of the video (%i of them as <name>.mp4)", result["removed"], result["linked"],
                 result["relinked"], result["renamed"])
        self.not_done(missed, log)
        return 1 if result["error"] or (wanted is not None and missed) else 0

    @staticmethod
    def not_waiting(item: Item) -> str:
        """Tell why accept does not take a GIF of the scan, if it does not.

        Args:
            item: Scan item.

        Returns:
            Empty for a GIF waiting for accept, else the reason.
        """
        row = item["row"] or {}
        status = row.get("status")
        if status == "rejected":
            if any((n["row"] or {}).get("status") == "converted" for n in item["names"]):
                return "rejected under another name of the same data - finish it with Reject"
            return "rejected"
        if status != "converted":
            return "not converted" if status in (None, "committed") else f"not converted ({status})"
        if item["kind"] == OriginFinder.MEDIAS:
            return "left alone by design: folder of a downloader with a medias table"
        return ""

    @staticmethod
    def renamed(steps: list[Step]) -> int:
        """Count the further names that will get another name than ``x.mp4``.

        Args:
            steps: Steps with ``others``.

        Returns:
            Their number (as far as the files tell before the run).
        """
        count = 0
        for step in steps:
            with contextlib.suppress(OSError):
                video = os.stat(step["names"][0]["video"])
                for other in step["others"]:
                    count += GifCommitter.video_target(other, (video.st_dev, video.st_ino))[1]
        return count

    @staticmethod
    def explain(title: str, missed: list[tuple[str, str]], log: logging.Logger) -> None:
        """Log the GIFs that stay, counted by reason.

        Args:
            title: Heading of the block.
            missed: GIF and reason.
            log: Logger.
        """
        if not missed:
            return
        log.info("%s: %i GIF(s), by reason:", title, len(missed))
        for reason, count in sorted(Counter(why for _path, why in missed).items(), key=lambda kv: -kv[1]):
            log.info("  %6i  %s", count, reason)

    def not_done(self, missed: list[tuple[str, str]], log: logging.Logger) -> str:
        """Report the GIFs that stayed: counts in the log, every GIF in a file.

        Args:
            missed: GIF and reason.
            log: Logger.

        Returns:
            Path of the report, or an empty text if every GIF was accepted.
        """
        if not missed:
            log.info("NOT DONE: nothing - every chosen GIF was accepted")
            return ""
        self.explain("NOT DONE", missed, log)
        path = self.data.file("reports", "accept-not-done", ".txt")
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", errors="surrogateescape") as handle:
            handle.write("".join(f"{why}\t{gif}\n" for gif, why in missed))
        log.info("  every GIF with its reason: %s", path)
        return path
