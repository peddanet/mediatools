"""The command ``gif``: animated GIFs become AV1 videos."""
from __future__ import annotations

import argparse
import concurrent.futures
import logging
import os
import time
from collections import Counter
from collections.abc import Callable
from typing import TypedDict

from mediatools.core.config import Config
from mediatools.core.datadir import DataDir
from mediatools.core.prompt import Prompt
from mediatools.core.runcontrol import RunControl
from mediatools.core.runlog import RunLog
from mediatools.core.walker import TreeWalker
from mediatools.gifs.committer import GifCommitter, Step
from mediatools.gifs.converter import GifConverter
from mediatools.gifs.origin import OriginFinder
from mediatools.gifs.records import GifRecords


class Item(TypedDict):
    """One GIF found by the scan.

    Keys:
        path: Path of the GIF.
        size: Size in bytes.
        kind: Downloader of the folder (``medias``, ``campaign``, ``plain``).
        row: Its row in the folder's ``gifs`` table, or None.
    """

    path: str
    size: int
    kind: str
    row: dict | None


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
        cmd.add_argument("--jobs", type=int, default=0, metavar="N",
                         help="GIFs encoded at the same time (default: a quarter of the CPU threads)")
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
        if args.convert:
            return self.convert(items, args.jobs, log)
        if args.commit:
            return self.commit(root, items, log, Prompt(assume_yes=args.yes))
        log.info("nothing was changed; next steps: --convert, check some videos, then --commit")
        return 0

    def records(self, folder: str) -> GifRecords:
        """Records of one folder.

        Args:
            folder: Folder.

        Returns:
            Its :class:`GifRecords` (database name from the configuration).
        """
        return GifRecords(folder, self.config.db_name())

    def scan(self, root: str, min_size: int, log: logging.Logger) -> list[Item]:
        """Find the GIFs with their origin and status.

        Args:
            root: Tree to search.
            min_size: Smallest GIF size in bytes.
            log: Logger.

        Returns:
            Items, largest first.
        """
        origins = OriginFinder(root)
        walker = TreeWalker()
        items: list[Item] = []
        again = 0
        last = time.monotonic()
        for folder, _dirs, files in walker.walk(root):
            if time.monotonic() - last > self.PROGRESS_SECONDS:
                log.info("  ... still looking: %i GIF(s) so far", len(items))
                last = time.monotonic()
            names = [n for n in files if n.lower().endswith(".gif")]
            if not names:
                continue
            records = self.records(folder)
            rows = records.all()
            kind = origins.kind(folder)
            for name in names:
                path = os.path.join(folder, name)
                if os.path.islink(path) or not os.path.isfile(path):
                    continue
                size = os.path.getsize(path)
                if size < min_size:
                    continue
                row = rows.get(name)
                if row and row["status"] == "committed":
                    row = self._returned(records, path, row, log)
                    again += row is not None
                items.append({"path": path, "size": size, "kind": kind, "row": row})
        if again:
            log.warning("%i GIF(s) were downloaded again after --commit (same content): marked converted "
                        "again, they go with the next --commit; a downloader fetches converted GIFs", again)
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
                  OriginFinder.PLAIN: "other folders (GIF is deleted after --commit)"}
        for kind, label in labels.items():
            group = [i for i in items if i["kind"] == kind]
            if not group:
                continue
            status = Counter((i["row"] or {}).get("status") or "new" for i in group)
            log.info("%s: %i GIF(s), %.1f GB - %s", label, len(group), sum(i["size"] for i in group) / 1e9,
                     ", ".join(f"{name} {count}" for name, count in sorted(status.items())))
        todo = [i for i in items if self.pending(i)]
        size = sum(i["size"] for i in todo)
        log.info("to convert: %i GIF(s), %.1f GB; estimate: about %.1f GB free after --commit "
                 "(videos about %.0f %% of the GIF size, measured on samples)",
                 len(todo), size / 1e9, size * (1 - self.ESTIMATE) / 1e9, self.ESTIMATE * 100)

    @staticmethod
    def pending(item: Item) -> bool:
        """Tell whether a GIF still has to be converted.

        Args:
            item: Scan item.

        Returns:
            True for new GIFs and for GIFs whose last attempt was made on a
            file of another size; never for folders of a downloader with a ``medias`` table.
        """
        if item["kind"] == OriginFinder.MEDIAS:
            return False
        row = item["row"]
        if row is None:
            return True
        if row["status"] in ("converted", "committed"):
            return False
        return row["size"] != item["size"]

    def _convert_one(self, item: Item) -> tuple[Item, str, str]:
        """Convert one GIF and record the outcome.

        Args:
            item: Scan item.

        Returns:
            ``(item, status, reason)``.
        """
        folder, name = os.path.split(item["path"])
        records = self.records(folder)
        video_name = records.video_name(name)
        video = os.path.join(folder, video_name)
        if os.path.lexists(video):
            reason = "taken: a file with the video's name exists already"
            records.put(name, size=item["size"], status="taken", reason=reason)
            return item, "taken", reason
        digest = records.sha256(item["path"])
        ok, reason = self.converter.convert(item["path"], video)
        if ok:
            records.put(name, size=item["size"], sha256=digest, video=video_name,
                        video_size=os.path.getsize(video), status="converted")
            return item, "converted", ""
        status = reason.split(":", 1)[0]
        records.put(name, size=item["size"], sha256=digest, status=status, reason=reason)
        return item, status, reason

    def convert(self, items: list[Item], jobs: int, log: logging.Logger) -> int:
        """Convert the pending GIFs, several at a time.

        Args:
            items: Scan result.
            jobs: Parallel encodes; 0 = a quarter of the CPU threads.
            log: Logger.

        Returns:
            0, or 1 if a GIF failed.
        """
        todo = [i for i in items if self.pending(i)]
        if not todo:
            log.info("nothing to convert")
            return 0
        jobs = jobs or max(1, (os.cpu_count() or 4) // 4)
        total = sum(i["size"] for i in todo)
        log.info("converting %i GIF(s), %.1f GB, %i at a time, %s; largest first",
                 len(todo), total / 1e9, jobs, self.converter.LABEL)
        counts: Counter = Counter()
        done_bytes = saved = 0
        start = last = time.monotonic()
        with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
            futures = [pool.submit(self._convert_one, item) for item in todo]
            for future in concurrent.futures.as_completed(futures):
                item, status, reason = future.result()
                counts[status] += 1
                done_bytes += item["size"]
                if status == "converted":
                    video = GifRecords.video_name(item["path"])
                    saved += item["size"] - os.path.getsize(video)
                else:
                    log.debug("%s: %s", item["path"], reason)
                if status == "failed":
                    log.warning("failed: %s - %s", item["path"], reason)
                now = time.monotonic()
                if now - last >= self.PROGRESS_SECONDS:
                    rate = done_bytes / max(now - start, 1e-6)
                    log.info("  %i/%i GIF(s), %.1f of %.1f GB, %.1f GB saved so far, about %.0f min left",
                             sum(counts.values()), len(todo), done_bytes / 1e9, total / 1e9, saved / 1e9,
                             (total - done_bytes) / max(rate, 1) / 60)
                    last = now
        log.info("done in %.0f min: %s; %.1f GB will be free after --commit",
                 (time.monotonic() - start) / 60,
                 ", ".join(f"{name} {count}" for name, count in sorted(counts.items())), saved / 1e9)
        log.info("check some videos, then: mediatools gif --commit")
        return 1 if counts["failed"] else 0

    def commit(self, root: str, items: list[Item], log: logging.Logger, prompt: Prompt) -> int:
        """Remove the converted GIFs after a final check.

        Args:
            root: Tree (searched for further names of the GIFs' data).
            items: Scan result.
            log: Logger.
            prompt: Asks for confirmation.

        Returns:
            0 done or declined, 1 if a GIF could not be removed.
        """
        steps: list[Step] = []
        for item in items:
            row = item["row"]
            if item["kind"] == OriginFinder.MEDIAS or not row or row["status"] != "converted":
                continue
            folder = os.path.dirname(item["path"])
            steps.append({"gif": item["path"], "video": os.path.join(folder, row["video"]),
                          "size": row["size"], "sha256": row["sha256"], "kind": item["kind"], "others": []})
        if not steps:
            log.info("nothing to commit: no converted GIFs (run --convert first)")
            return 0
        committer = GifCommitter(log)
        committer.other_names(root, steps)
        links = sum(1 for s in steps if s["kind"] == OriginFinder.CAMPAIGN)
        others = sum(len(s["others"]) for s in steps)
        log.info("plan: %i GIF(s), %.1f GB: %i deleted, %i replaced by a link to the video; %i further "
                 "name(s) of their data (hard links) get a .mp4 name", len(steps),
                 sum(s["size"] for s in steps) / 1e9, len(steps) - links, links, others)
        plan = self.data.file("plans", "gif-commit", ".json")
        committer.write(plan, steps)
        log.info("plan stored: %s", plan)
        log.info("the GIFs cannot be restored by mediatools afterwards - only from a backup")
        if not prompt.yes_no(f"Remove {len(steps)} GIF(s)?"):
            log.info("nothing was changed")
            return 0

        def record(step: Step) -> None:
            """Mark one GIF as committed.

            Args:
                step: Finished step.
            """
            folder, name = os.path.split(step["gif"])
            self.records(folder).set_status(name, "committed")

        result = committer.apply(steps, GifRecords.sha256, record)
        log.info("done: %i deleted, %i replaced by a link, %i skipped (changed), %i error(s); %.1f GB freed",
                 result["removed"], result["linked"], result["skipped"], result["error"], result["freed"] / 1e9)
        return 1 if result["error"] else 0
