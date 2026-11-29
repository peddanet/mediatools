"""The database maintenance commands ``rename-db`` and ``db-check``."""
from __future__ import annotations

import argparse
import logging
import os
from collections.abc import Callable

from mediatools.core.config import Config
from mediatools.core.runlog import RunLog
from mediatools.core.walker import TreeWalker
from mediatools.shrink.database import ShrinkDatabase
from mediatools.shrink.dbrenamer import DatabaseRenamer


class DatabaseCommand:
    """Runs ``mediatools rename-db`` and ``mediatools db-check``.

    ``db-check`` finds shrink databases that several directories share (one
    file with several hard links) and rows that belong to other
    directories; with ``--fix`` it gives every directory a database file of
    its own (see :meth:`ShrinkDatabase.own`). Videos are never touched.

    Attributes:
        directory: Validates a directory argument and returns it absolute.
        config: Configuration (collection root, database name).
    """

    PROGRESS_EVERY = 250

    def __init__(self, directory: Callable[[str], str], config: Config | None = None):
        """Store the helpers.

        Args:
            directory: Validates a directory argument (raises on error).
            config: Configuration; read from the default place if None.
        """
        self.directory = directory
        self.config = config or Config()

    @staticmethod
    def add_parser(sub: argparse._SubParsersAction) -> None:
        """Define the subcommands ``rename-db`` and ``db-check``.

        Args:
            sub: Sub-parser collection of the main parser.
        """
        cmd = sub.add_parser("rename-db", help="rename shrink databases OLD -> NEW "
                                               "(NEW is stored as [shrink] db_name)")
        cmd.add_argument("old", help="current database file name")
        cmd.add_argument("new", help="new database file name")
        cmd.add_argument("path", nargs="?", help="directory (default: [collection] root)")
        cmd.add_argument("--dry-run", action="store_true", help="only list what would change")
        cmd.set_defaults(handler=lambda directory, args: DatabaseCommand(directory).rename(args))

        cmd = sub.add_parser("db-check", help="find shrink databases shared by several "
                                              "directories (hard links) and rows of other "
                                              "directories; --fix repairs them")
        cmd.add_argument("path", nargs="?", help="directory (default: [collection] root)")
        cmd.add_argument("--fix", action="store_true",
                         help="give every directory a database file of its own and remove "
                              "rows of other directories (videos are not touched)")
        cmd.set_defaults(handler=lambda directory, args: DatabaseCommand(directory).check(args))

    def rename(self, args: argparse.Namespace) -> int:
        """Run ``mediatools rename-db``.

        Args:
            args: Parsed arguments.

        Returns:
            0 on success or dry run, 1 if a file could not be renamed.
        """
        root = self.directory(self.config.require_path("collection", "root", args.path))
        run = RunLog("rename-db")
        renamer = DatabaseRenamer(root, args.old, args.new, run.logger)
        plan = renamer.plan()
        conflicts = [src for src, _dst, status in plan if status == "conflict"]
        run.logger.info("%i file(s) %r -> %r below %s, %i conflict(s)",
                        len(plan) - len(conflicts), args.old, renamer.new, root, len(conflicts))
        for path in conflicts[:10]:
            run.logger.warning("    target name exists, left alone: %s", path)
        if args.dry_run:
            run.logger.info("dry run - nothing renamed, configuration unchanged")
            return 0
        counts = renamer.apply(plan)
        run.logger.info("done: %s", counts)
        if args.new != self.config.db_name():
            self.config.set_value("shrink", "db_name", args.new)
            run.logger.info("[shrink] db_name = %s stored in %s", args.new, self.config.path)
        return 1 if counts["error"] else 0

    def check(self, args: argparse.Namespace) -> int:
        """Run ``mediatools db-check``.

        Args:
            args: Parsed arguments (``path``, ``fix``).

        Returns:
            0; 1 if problems were found and not fixed.
        """
        root = self.directory(self.config.require_path("collection", "root", args.path))
        run = RunLog("db-check")
        log = run.logger
        name = self.config.db_name()
        log.info("database check below %s (database name %s)%s", root, name,
                 "" if args.fix else " - report only, nothing is changed (--fix repairs)")
        databases = self.find(root, name)
        log.info("%i database(s) found", len(databases))
        totals = self.inspect(databases, log, args.fix)
        groups = totals.pop("groups")
        log.info("shared database files: %i (directories sharing them: %s)", len(groups),
                 ", ".join(str(n) for n in sorted(groups.values(), reverse=True)[:10]) or "-")
        log.info("databases with rows of other directories: %i", totals["affected"])
        log.info("rows of other directories: %i 'done' row(s), %i failure row(s)",
                 totals["files"], totals["failures"])
        log.info("videos here that counted as shrunk only because of another directory: %i "
                 "(they are planned again by the next shrink run)", totals["hidden"])
        if args.fix:
            log.info("repaired: %i database(s); log %s", totals["repaired"], run.path)
            return 0
        if totals["affected"] or groups:
            log.info("to repair: mediatools db-check --fix %s", root)
            return 1
        return 0

    @staticmethod
    def find(root: str, name: str) -> list[str]:
        """List the directories below a root that hold a database.

        Args:
            root: Start directory.
            name: Database file name.

        Returns:
            Directories in walk order.
        """
        return [dirpath for dirpath, _dirs, files in TreeWalker().walk(root) if name in files]

    def inspect(self, directories: list[str], log: logging.Logger, fix: bool) -> dict:
        """Check (and with ``fix`` repair) the database of each directory.

        Args:
            directories: Directories with a database.
            log: Logger.
            fix: Repair, not only report.

        Returns:
            Counters ``affected``, ``files``, ``failures``, ``hidden``,
            ``repaired`` and ``groups`` (``(st_dev, st_ino)`` of shared files
            -> number of directories found sharing it).
        """
        totals: dict = {"affected": 0, "files": 0, "failures": 0, "hidden": 0, "repaired": 0,
                        "groups": {}}
        keys: dict[str, tuple[int, int] | None] = {}
        name = self.config.db_name()
        for dirpath in directories:                  # before any repair changes link counts
            try:
                info = os.stat(os.path.join(dirpath, name))
            except OSError:
                continue
            if info.st_nlink > 1:
                key = (info.st_dev, info.st_ino)
                totals["groups"][key] = totals["groups"].get(key, 0) + 1
        for number, dirpath in enumerate(directories, 1):
            if number % self.PROGRESS_EVERY == 0:
                log.info("  … %i of %i databases checked", number, len(directories))
            database = ShrinkDatabase(dirpath, log if fix else None, name)
            if not database.exists():
                continue
            found = database.foreign(keys)
            if found["files"] or found["failures"]:
                totals["affected"] += 1
            for kind in ("files", "failures", "hidden"):
                totals[kind] += len(found[kind])
            if fix and database.own(keys) is not None:
                totals["repaired"] += 1
        return totals
