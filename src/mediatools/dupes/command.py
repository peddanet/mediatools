"""The read-only command ``duplicates``."""
from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Callable

from mediatools.core.config import Config
from mediatools.core.datadir import DataDir
from mediatools.core.durationcache import DurationCache
from mediatools.core.prompt import Prompt
from mediatools.core.runcontrol import RunControl
from mediatools.core.runlog import RunLog
from mediatools.dupes.finder import DuplicateFinder, Entry
from mediatools.dupes.hashcache import HashCache
from mediatools.dupes.linker import DuplicateLinker


class DuplicatesCommand:
    """Runs ``mediatools duplicates``: report exact and likely duplicates.

    Without ``--link`` nothing is changed. The console shows counts and
    sizes only; the report
    ``<state>/reports/duplicates_<time>.tsv`` lists every file of every
    group (stage, group, size, playing time, hard links, digest, path) for
    the review.

    Attributes:
        directory: Validates a directory argument and returns it absolute.
        config: Configuration (collection root).
        data: Data directories (caches, reports).
    """

    LISTED = 10

    def __init__(self, directory: Callable[[str], str], config: Config | None = None,
                 data: DataDir | None = None):
        """Store the helpers.

        Args:
            directory: Validates a directory argument (raises on error).
            config: Configuration; read from the default place if None.
            data: Data directories; the default ones if None.
        """
        self.directory = directory
        self.config = config or Config()
        self.data = data or DataDir()

    @staticmethod
    def add_parser(sub: argparse._SubParsersAction) -> None:
        """Define the subcommand ``duplicates``.

        Args:
            sub: Sub-parser collection of the main parser.
        """
        cmd = sub.add_parser("duplicates", help="report videos stored more than once: identical "
                                                "files and likely copies (same name ID, same "
                                                "playing time) - changes nothing")
        cmd.add_argument("path", nargs="?", help="directory (default: [collection] root)")
        cmd.add_argument("--min-size", type=float, default=1.0, metavar="MB",
                         help="leave out files smaller than this (default 1 MB)")
        cmd.add_argument("--exact-only", action="store_true",
                         help="only identical files, no likely copies (no ffprobe)")
        cmd.add_argument("--link", action="store_true",
                         help="replace identical copies by hard links to one file per group "
                              "(plan first, asks; undo with --undo PLAN)")
        cmd.add_argument("--undo", metavar="PLAN",
                         help="give the names replaced by a --link plan copies of their own again")
        cmd.add_argument("--yes", action="store_true", help="do not ask before --link or --undo")
        cmd.set_defaults(handler=lambda directory, args: DuplicatesCommand(directory).run(args))

    def run(self, args: argparse.Namespace) -> int:
        """Run the command.

        Args:
            args: Parsed arguments (``path``, ``min_size``, ``exact_only``).

        Returns:
            0; with ``--link``/``--undo`` see :meth:`link` and :meth:`undo`;
            3 while a shrink job runs.
        """
        run = RunLog("duplicates")
        log = run.logger
        if (args.link or args.undo) and RunControl("shrink").active_pid():
            log.error("a shrink job is running - stop it first (it may be encoding one of the files)")
            return 3
        if args.undo:
            return self.undo(args.undo, log, Prompt(assume_yes=args.yes))
        root = self.directory(self.config.require_path("collection", "root", args.path))
        log.info("duplicates below %s - %s", root, "hard links for identical copies (asks first)"
                 if args.link else "report only, nothing is changed")
        finder = DuplicateFinder(root, log, hashes=HashCache(self.data.cache_file("duplicates_sha256.tsv")),
                                 durations=DurationCache(self.data.cache_file("triage_durations.tsv")),
                                 min_size=int(args.min_size * 1e6))
        entries = finder.scan()
        linked = sum(len(e["names"]) - 1 for e in entries)
        log.info("%i video file(s) of at least %.0f MB, %.1f GB; %i further name(s) are hard links "
                 "(shared data, no duplicates)", len(entries), args.min_size,
                 sum(e["size"] for e in entries) / 1e9, linked)
        exact = finder.exact(entries)
        if args.link:
            return self.link(exact, log, Prompt(assume_yes=args.yes))
        likely = [] if args.exact_only else finder.likely(entries, exact)
        self.summary(log, "exact duplicates (identical content)", exact)
        if not args.exact_only:
            self.summary(log, "likely duplicates (same name ID and playing time)", likely)
        report = self.write(exact, likely)
        log.info("report with every file: %s", report)
        log.info("nothing was changed; replacing copies by hard links is a separate step")
        return 0

    def link(self, exact: list[list[Entry]], log: logging.Logger, prompt: Prompt) -> int:
        """Plan, confirm and apply hard links for the exact duplicates.

        Args:
            exact: Exact groups.
            log: Logger.
            prompt: Asks for confirmation.

        Returns:
            0 done or declined, 1 if a replacement failed.
        """
        linker = DuplicateLinker(log)
        steps, counts = linker.plan(exact)
        log.info("plan: %i group(s), %i name(s) become hard links, %.2f GB freed",
                 counts["groups"], counts["names"], counts["freed"] / 1e9)
        if counts["outside"]:
            log.info("  %i replaced file(s) keep their data: they have a name outside the tree",
                     counts["outside"])
        if counts["other_fs"]:
            log.info("  %i group(s) left out: their files lie on different file systems", counts["other_fs"])
        if not steps:
            log.info("nothing to link")
            return 0
        plan = self.data.file("plans", "duplicates", ".json")
        linker.write(plan, steps)
        log.info("plan stored: %s", plan)
        if not prompt.yes_no(f"Replace {counts['names']} name(s) by hard links?"):
            log.info("nothing was changed")
            return 0
        done = linker.apply(steps)
        log.info("done: %i linked, %i skipped (changed since planning), %i error(s)",
                 done["linked"], done["skipped"], done["error"])
        log.info("undo: mediatools duplicates --undo %s", plan)
        return 1 if done["error"] else 0

    def undo(self, plan: str, log: logging.Logger, prompt: Prompt) -> int:
        """Restore copies of their own for the names of a --link plan.

        Args:
            plan: Plan file.
            log: Logger.
            prompt: Asks for confirmation.

        Returns:
            0 done or declined, 1 if the plan cannot be read or a copy failed.
        """
        linker = DuplicateLinker(log)
        try:
            steps = linker.read(plan)
        except (OSError, ValueError) as error:
            log.error("cannot read the plan: %s", error)
            return 1
        need = sum(step["size"] for step in steps) / 1e9
        log.info("undo: %i name(s) get copies of their own again (up to %.2f GB more space needed)",
                 len(steps), need)
        if not prompt.yes_no("Restore the copies?"):
            log.info("nothing was changed")
            return 0
        done = linker.undo(steps)
        log.info("done: %i restored, %i skipped (no longer a link to the kept file), %i error(s)",
                 done["restored"], done["skipped"], done["error"])
        return 1 if done["error"] else 0

    def summary(self, log: logging.Logger, title: str, groups: list[list[Entry]]) -> None:
        """Log counts and the largest groups (sizes only, no names).

        Args:
            log: Logger.
            title: Heading.
            groups: Groups, largest saving first.
        """
        files = sum(len(g) for g in groups)
        freed = sum(DuplicateFinder.saving(g) for g in groups)
        log.info("%s: %i group(s), %i file(s); keeping only the smallest file of each group "
                 "would free %.2f GB", title, len(groups), files, freed / 1e9)
        for number, group in enumerate(groups[:self.LISTED], 1):
            sizes = ", ".join(f"{e['size'] / 1e6:.1f}" for e in sorted(group, key=lambda e: -e["size"]))
            log.info("  group %i: %i files of %s MB -> %.2f GB", number, len(group), sizes,
                     DuplicateFinder.saving(group) / 1e9)

    def write(self, exact: list[list[Entry]], likely: list[list[Entry]]) -> str:
        """Write the report.

        Args:
            exact: Exact groups.
            likely: Likely groups.

        Returns:
            Path of the report.
        """
        path = self.data.file("reports", "duplicates", ".tsv")
        with open(path, "w", encoding="utf-8", errors="surrogateescape") as handle:
            handle.write("stage\tgroup\tsize_bytes\tseconds\tlinks\tsha256\tpath\n")
            for stage, groups in (("exact", exact), ("likely", likely)):
                for number, group in enumerate(groups, 1):
                    for entry in sorted(group, key=lambda e: -e["size"]):
                        seconds = entry.get("duration")
                        handle.write(f"{stage}\t{number}\t{entry['size']}\t"
                                     f"{'' if seconds is None else f'{seconds:.1f}'}\t{entry['links']}\t"
                                     f"{entry.get('digest', '')}\t{entry['path']}\n")
        os.chmod(path, 0o600)
        return path
