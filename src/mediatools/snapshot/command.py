"""Dispatch of ``mediatools snapshot <action>``."""
from __future__ import annotations

import argparse
import logging
import os
import shutil
import sys

from mediatools.core.config import Config
from mediatools.core.prompt import Prompt
from mediatools.core.runlog import RunLog
from mediatools.snapshot.listing import SnapshotListing
from mediatools.snapshot.restorer import RestoreRequest, SnapshotRestorer
from mediatools.snapshot.settings import SnapshotSettings
from mediatools.snapshot.snapshotter import Snapshotter
from mediatools.snapshot.trigger import SystemdTrigger


class SnapshotCommand:
    """Runs one action of the ``snapshot`` subcommand.

    ``ask`` and ``list`` write no log file; every other action logs to
    ``<state>/logs/snapshot_*.log``.
    """

    NEEDS_PATH = {
        "base": "base needs the copy of the source on the disk, e.g.\n"
                "  mediatools snapshot base /media/USER/BACKUP/home",
        "adopt": "adopt needs the existing mirror on the disk, e.g.\n"
                 "  mediatools snapshot adopt /media/USER/BACKUP/collection",
        "restore": "restore needs a state, e.g.\n"
                   "  mediatools snapshot restore alpha.0 Documents --dry-run",
    }
    """Actions that need the positional argument, with the example shown when it is missing."""

    def run(self, args: argparse.Namespace) -> int:
        """Run the action.

        Args:
            args: Parsed arguments.

        Returns:
            Exit code of the action.

        Raises:
            SystemExit: If an action that needs a path or state gets none.
        """
        if args.action == "ask":
            return self.ask(args)
        settings = SnapshotSettings.from_config(Config())
        if args.action == "list":
            for entry in SnapshotListing(settings).entries():
                print(entry.line())
            return 0
        if args.action in self.NEEDS_PATH and not args.existing:
            raise SystemExit("Error: " + self.NEEDS_PATH[args.action])
        run = RunLog("snapshot")
        try:
            return self.logged(args, settings, run.logger)
        finally:
            run.close()

    def logged(self, args: argparse.Namespace, settings: SnapshotSettings, logger: logging.Logger) -> int:
        """Run an action that writes a log.

        Args:
            args: Parsed arguments.
            settings: Validated settings.
            logger: :class:`logging.Logger`.

        Returns:
            Exit code of the action.
        """
        prompt = Prompt(args.yes)
        if args.action == "restore":
            return SnapshotRestorer(settings, logger, prompt).restore(RestoreRequest(
                args.existing, args.part, args.target, args.update, args.delete, args.dry_run))
        if args.action == "install-trigger":
            return self.install_trigger(settings, logger)
        snap = Snapshotter(settings, logger, prompt)
        actions = {
            "check": lambda: 0 if snap.check() and snap.probe_report() else 1,
            "base": lambda: snap.set_base(args.existing, args.accept_divergence),
            "adopt": lambda: snap.adopt(args.existing, keep_stand0=not args.no_stand0),
            "init": snap.init,
            "run": lambda: snap.run(dry_run=args.dry_run),
            "status": snap.status,
        }
        return actions[args.action]()

    @staticmethod
    def ask(args: argparse.Namespace) -> int:
        """Offer a snapshot run at the start of an interactive shell.

        Silent if the standard input is no terminal or ``[snapshot]`` is not
        configured; no log file is written unless a run starts.

        Args:
            args: Parsed arguments.

        Returns:
            0, or the exit code of the run.
        """
        if not sys.stdin.isatty():
            return 0
        try:
            settings = SnapshotSettings.from_config(Config())
        except SystemExit:
            return 0
        quiet = logging.getLogger("mediatools.snapshot.ask")
        if not Snapshotter(settings, quiet, Prompt(args.yes)).ask_ready():
            return 0
        run = RunLog("snapshot")
        try:
            return Snapshotter(settings, run.logger, Prompt(args.yes)).run(confirmed=True)
        finally:
            run.close()

    @staticmethod
    def install_trigger(settings: SnapshotSettings, logger: logging.Logger) -> int:
        """Install the systemd user unit after checking the mount unit.

        Args:
            settings: Validated snapshot settings.
            logger: :class:`logging.Logger`.

        Returns:
            0 on success, 1 if the disk's mount unit is not known.
        """
        launcher = shutil.which("mediatools") or os.path.abspath(sys.argv[0])
        trigger = SystemdTrigger(settings.disk, launcher)
        if not trigger.mount_unit_known():
            logger.error("systemd does not report %s as active - attach and mount the disk "
                         "first, then repeat", trigger.mount_unit())
            return 1
        path = trigger.install()
        logger.info("written: %s\nactivate with (normal user):\n"
                    "  systemctl --user daemon-reload\n"
                    "  systemctl --user enable %s", path, trigger.NAME)
        return 0
