"""Animated GIFs as a media class of ``shrink``: the shrink job machinery, a GIF step."""
from __future__ import annotations

import argparse
import logging
import os
from collections import Counter
from collections.abc import Callable

from mediatools.core.config import Config
from mediatools.core.prompt import Prompt
from mediatools.core.runlog import RunLog
from mediatools.gifs.command import GifCommand, Item
from mediatools.gifs.converter import GifConverter
from mediatools.gifs.records import GifRecords
from mediatools.gifs.rejecter import GifRejecter
from mediatools.shrink.database import ShrinkDatabase
from mediatools.shrink.fileresult import FileResult
from mediatools.shrink.options import ShrinkOptions
from mediatools.shrink.shrinker import Shrinker


class GifEncoder:
    """Encoder interface of :class:`Shrinker` around :class:`GifConverter`.

    ``encode(src, dst)`` writes ``x.mp4`` (``dst``) next to the GIF, or
    checks ``dst`` if it exists (:meth:`GifConverter.make`); the GIF stays.
    :attr:`failure` holds the reason of a refusal (``small: ...``,
    ``transparent: ...``, ``larger: ...``, ``failed: ...``, ``interrupted:
    ...``). How each GIF got its video goes into :attr:`outputs`, shared by
    all slots (since 1.32.0).

    Attributes:
        converter: The GIF converter of this slot.
        failure: Reason of the last refusal, else empty.
        aborted: True after :meth:`abort`.
        outputs: ``(video, how, broken)`` by GIF: the video that stands for it,
            ``adopted``/``converted``/``replaced``/``own``, and device and
            inode of a broken video it replaced (else None).
    """

    def __init__(self, converter: GifConverter | None = None,
                 outputs: dict[str, tuple[str, str, tuple[int, int] | None]] | None = None):
        """Create the slot's converter.

        Args:
            converter: Converter; a new one if None.
            outputs: Shared :attr:`outputs`; a new dict if None.
        """
        self.converter = converter or GifConverter()
        self.failure = ""
        self.aborted = False
        self.outputs = outputs if outputs is not None else {}

    def clone(self) -> GifEncoder:
        """Return an encoder for another parallel slot.

        Returns:
            A new encoder with its own converter and the shared outputs.
        """
        return GifEncoder(GifConverter(self.converter.ffmpeg, self.converter.ffprobe, self.converter.timeout),
                          self.outputs)

    def encode(self, src: str, dst: str, on_progress: Callable[[float], None] | None = None) -> bool:
        """Convert one GIF.

        Args:
            src: The GIF.
            dst: The video to write (``x.mp4``), or an existing ``x.mp4`` to check.
            on_progress: Called with the done share (0..1) of the GIF: checks,
                encode (frames written) and the checks of the video.

        Returns:
            True if the GIF has a video that passed every check.
        """
        self.failure = ""
        existing = dst if os.path.lexists(dst) else ""
        info = os.stat(existing) if existing else None
        if existing:
            ok, reason, video, how = self.converter.make(src, existing, on_progress)
        else:
            video, how = dst, "converted"
            ok, reason = self.converter.convert(src, dst, on_progress)
        broken = (info.st_dev, info.st_ino) if info is not None and how == "replaced" else None
        if ok:
            self.outputs[src] = (video, how, broken)
        self.failure = reason
        if on_progress is not None:
            on_progress(1.0)
        return ok

    def abort(self) -> None:
        """Stop the running conversion at once (second Ctrl+C, ``stop --now``)."""
        self.aborted = True
        self.converter.abort()


class GifShrinker(Shrinker):
    """``mediatools shrink --media gif``: the shrink run with a GIF step.

    Everything around the single file is the shrink machinery and behaves
    as for videos: background run, ``attach``, ``status``, ``stop``
    (after the current files) and ``stop --now``, ``reload``, queue, sleep
    lock, progress line with the files in work and the time left, result
    table, ledger and log file. Only planning and the step per file differ:

    * planning uses the GIF scan (one entry per file with all hard-linked
      names, origin per folder, rows of the ``gifs`` table) and skips GIFs
      converted earlier and - without ``--retry-failed`` - failed ones;
    * each GIF becomes ``x.mp4`` next to it (AV1 4:2:0 CRF 30); the GIF stays
      until ``shrink --media gif --accept``; every further name gets its
      ``.mp4`` name as a hard link of the one video;
    * nothing goes into the shrink tables ``files``/``failures``; results
      go into the ``gifs`` table of the folder.

    Attributes:
        command: The GIF command whose scan and records are used.
        items: Scan items by the path the video is encoded from.
        min_size: Smallest GIF size in bytes.
    """

    NOUN = "GIFs"
    LABELS = {"converted": "gif", "transparent": "TRANSP", "small": "SMALL", "larger": "LARGER",
              "failed": "FAILED", "taken": "TAKEN", "still": "STILL"}

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    def __init__(self, root: str, logger, opts: ShrinkOptions, command: GifCommand,
                 min_size: int, encoder: GifEncoder | None = None):
        """Prepare the run.

        Args:
            root: Collection folder.
            logger: Logger of the run.
            opts: Shrink options (``jobs``, ``retry_failed``, ``db_name``).
            command: GIF command (scan, records).
            min_size: Smallest GIF size in bytes.
            encoder: GIF encoder; a new one if None.
        """
        self.gif_encoder = encoder or GifEncoder()
        super().__init__(root, logger, opts, self.gif_encoder)  # type: ignore[arg-type]  # same interface
        self.command = command
        self.min_size = min_size
        self.items: dict[str, Item] = {}
        self.digests: dict[str, str] = {}
        self.counts: Counter = Counter()

    def plan(self) -> list[tuple[str, int]]:
        """Scan the GIFs and list those to convert, largest first.

        Returns:
            ``(path, size)`` pairs.
        """
        items = self.command.scan(self.root, self.min_size, self.log)
        self.command.report(items, self.log)
        todo = self.command.announce(items, self.opts.retry_failed, self.log)
        self.items = {item["path"]: item for item in todo}
        self.stats["skipped"] = len(items) - len(todo)
        return [(item["path"], item["size"]) for item in todo]

    def mode_text(self) -> str:
        """Describe what the run does with the GIFs.

        Returns:
            The mode for the first log line.
        """
        return "GIFs to AV1 videos next to them, GIFs stay until --accept"

    def _report_plan(self, todo: list[tuple[str, int]], total: int, rate: float | None) -> None:
        """Log the size of the plan (the GIF scan has reported the rest).

        Args:
            todo: Planned GIFs.
            total: Their total size in bytes.
            rate: Measured speed in source bytes per second, or None.
        """
        del rate
        self.log.info("to encode: %i GIF file(s), %.1f GB", len(todo), total / 1e9)

    def settings(self) -> dict[str, object]:
        """Return the settings of this run.

        Returns:
            ``media``, ``codec``, ``jobs``, ``retry_failed``.
        """
        return {"media": "gif", "codec": GifConverter.LABEL, "jobs": self.opts.jobs,
                "retry_failed": self.opts.retry_failed}

    def _prepare(self, path: str, size: int) -> tuple[str, ShrinkDatabase] | None:
        """Check one planned GIF.

        Args:
            path: The GIF the video is encoded from.
            size: Its size when planned.

        Returns:
            ``(x.mp4, database)``, or None if the GIF is gone or changed, or
            its ``.mp4`` names are taken in a way no check can resolve. If an
            ``x.mp4`` exists already, that video is returned: the step then
            checks it (:meth:`GifConverter.adopt`) instead of encoding
            (since 1.30.0; before, every such GIF was recorded ``taken``).
        """
        item = self.items.get(path)
        if item is None or not os.path.isfile(path) or os.path.getsize(path) != size:
            return None
        video, reason = self.command.existing_video(item)
        if reason:
            self.command.record_all(item, size=size, status="taken", reason=reason)
            self._result(FileResult(path, "TAKEN", size))
            self.counts["taken"] += 1
            self.log.info("GIF left as it is: %s - %s", reason, path)
            return None
        self.digests[path] = GifRecords.sha256(path)
        return video or GifRecords.video_name(path), self.database(os.path.dirname(path))

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    def _complete(self, path: str, size: int, out: str, database: ShrinkDatabase, ok: bool,
                  length: float | None, took: float, share: int = 1, reason: str = "") -> None:
        """Record the outcome of one GIF.

        Args:
            path: The GIF.
            size: Its size.
            out: The video (``x.mp4``).
            database: Database of its folder (unused: results go to ``gifs``).
            ok: True if the video passed every check.
            length: Playing time, or None.
            took: Wall-clock seconds.
            share: Encodes that ran at the same time.
            reason: Why the GIF was not converted, if not ``ok``.
        """
        del database
        item = self.items[path]
        digest = self.digests.pop(path, None)
        status = "converted" if ok else (reason.split(":", 1)[0] if reason else "failed")
        if self.flags["abort"] or status == "interrupted":
            return                                   # not recorded: converted next time
        if not ok:
            self.command.record_all(item, size=size, sha256=digest, status=status, reason=reason)
            self.counts[status] += 1
            if status == "failed":
                self.found["failed"].append(path)
                self.stats["failed"] += 1
                self.log.warning("GIF not converted: %s - %s", reason, path)
            else:
                self.log.info("GIF left as it is: %s - %s", reason, path)
            self._result(FileResult(path, self.LABELS.get(status, status.upper()[:6]), size, None, length, took))
            return
        out, how, broken = self.gif_encoder.outputs.pop(path, (out, "converted", None))
        if broken is not None:
            self.command.drop_broken(item, broken)
        out_size = os.path.getsize(out)
        videos = self.command.link_names(item, out)
        self.command.record_all(item, videos, size=size, sha256=digest, video=True, video_size=out_size,
                                status="converted", reason=GifCommand.HOW.get(how))
        if how == "adopted":
            self.counts["adopted"] += 1
            self.log.info("existing x.mp4 adopted as the conversion (decodes, same pictures, size and time): %s",
                          path)
        else:
            if how != "converted":
                self.counts[how] += 1
                self.log.info("%s: %s", GifCommand.HOW[how], path)
            self.state["throughput"].add(size, took / max(1, share), out_size)
        self.counts["converted"] += 1
        self.counts["saved"] += size - out_size
        self._result(FileResult(path, "gif", size, out_size, length, took))

    def _broken(self, path: str, size: int) -> bool:
        """GIFs get no trial decode of the video kind.

        Args:
            path: The GIF.
            size: Its size.

        Returns:
            False.
        """
        del path, size
        return False

    def _finish(self) -> None:
        """Log the summary of the GIF run."""
        counts = self.counts
        self.log.info("=" * 70)
        self.log.info("converted: %i (of them %i existing x.mp4 adopted, %i broken x.mp4 replaced, %i under a free "
                      "name next to an x.mp4 of another size) | left out before (converted earlier "
                      "or failed): %i | single image (stays a GIF): %i | transparent: %i | smaller than 64x64: %i "
                      "| video not smaller: %i | .mp4 name taken (existing x.mp4 not this GIF's video): %i "
                      "| failed: %i", counts["converted"], counts["adopted"], counts["replaced"], counts["own"],
                      self.stats["skipped"],
                      counts["still"], counts["transparent"], counts["small"], counts["larger"], counts["taken"],
                      counts["failed"])
        self.log.info("%.1f GB will be free after 'mediatools shrink --media gif --accept' (the GIFs stay "
                      "until then)", counts["saved"] / 1e9)
        if self.flags["stop"]:
            self.log.info("stopped by the user - the next run continues with the GIFs left")
        for path in self.found["failed"]:
            self.log.info("  FAILED: %s", path)

    @staticmethod
    def add_options(cmd: argparse.ArgumentParser) -> None:
        """Add the GIF options to the ``shrink`` parser.

        Args:
            cmd: The ``shrink`` sub-parser.
        """
        cmd.add_argument("--media", choices=("video", "gif"), default="video",
                         help="video (default): HEVC in place; gif: animated GIFs become x.mp4 (AV1) next "
                              "to the GIF, the GIF stays until --accept")
        cmd.add_argument("--accept", action="store_true",
                         help="with --media gif: remove the converted GIFs (folders of a downloader with "
                              "campaign tables keep x.gif as a link to x.mp4); asks first unless --yes")
        cmd.add_argument("--accept-gif", action="append", metavar="GIF",
                         help="with --media gif: like --accept, but only this GIF (repeatable; PATH is the "
                              "job folder)")
        cmd.add_argument("--reject", action="append", metavar="GIF",
                         help="with --media gif: keep this converted GIF and delete its video; it is not "
                              "converted again (repeatable); asks first unless --yes")
        cmd.add_argument("--reject-still", action="store_true",
                         help="with --media gif: once, for GIFs converted before 1.31.0 - delete the video of "
                              "every converted GIF below PATH that is a single image (one frame or all frames "
                              "equal); the GIF stays, status 'still'; asks first unless --yes")
        cmd.add_argument("--reject-all", action="store_true",
                         help="with --media gif: --reject for every converted GIF below PATH (from --min-size "
                              "on); asks first unless --yes")

    @staticmethod
    def jobs(args: argparse.Namespace, config: Config) -> int:
        """Parallel GIF encodes: --jobs, else ``[shrink] gif_jobs``, else a quarter of the CPU threads.

        Args:
            args: Parsed arguments.
            config: Configuration.

        Returns:
            Number of GIFs encoded at the same time.
        """
        if args.jobs is not None:
            return max(1, args.jobs)
        if config.get("shrink", "gif_jobs"):
            return max(1, config.integer("shrink", "gif_jobs"))
        return max(1, (os.cpu_count() or 4) // 4)

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    @classmethod
    def create(cls, root: str, logger: logging.Logger, args: argparse.Namespace, config: Config,
               directory: Callable[[str], str]) -> tuple[GifShrinker, str]:
        """Build the GIF run of ``shrink --media gif``.

        Args:
            root: Collection folder.
            logger: Logger of the run.
            args: Parsed ``shrink`` arguments.
            config: Configuration.
            directory: Validates a directory argument.

        Returns:
            The shrinker and the wording of the start question.
        """
        min_size = args.min_size if args.min_size is not None else 1_000_000
        opts = ShrinkOptions(False, frozenset({".gif"}), config.db_name(), "largest", 0.0,
                             args.retry_failed, min_size, None, cls.jobs(args, config))
        shrinker = cls(root, logger, opts, GifCommand(directory, config), min_size)
        return shrinker, "write x.mp4 next to the GIFs (the GIFs stay until --accept)"

    @staticmethod
    def reject(directory: Callable[[str], str], root: str, args: argparse.Namespace) -> int:
        """Run the reject step of the review: delete the videos of some GIFs.

        Args:
            directory: Validates a directory argument.
            root: Collection folder.
            args: Parsed ``shrink`` arguments (``reject``: the GIFs).

        Returns:
            Exit code of :meth:`GifRejecter.reject`, or 2 with wrong options.
        """
        if args.media != "gif" or args.accept or args.accept_gif or \
                sum(map(bool, (args.reject, args.reject_all, args.reject_still))) > 1:
            print("--reject / --reject-all / --reject-still work with --media gif, one of them, and not "
                  "together with --accept")
            return 2
        log = RunLog("gif").logger
        command = GifCommand(directory)
        rejecter = GifRejecter(command, log)
        if args.reject_still:
            return rejecter.reject_still(command.search_root(root), root, args.min_size or 0,
                                         Prompt(assume_yes=args.yes))
        if args.reject_all:
            return rejecter.reject_all(command.search_root(root), root, args.min_size or 0,
                                       Prompt(assume_yes=args.yes))
        return rejecter.reject(command.search_root(root), args.reject, Prompt(assume_yes=args.yes))

    @staticmethod
    def accept(directory: Callable[[str], str], root: str, args: argparse.Namespace) -> int:
        """Run the accept step: remove the converted GIFs.

        Args:
            directory: Validates a directory argument.
            root: Collection folder.
            args: Parsed ``shrink`` arguments.

        Returns:
            Exit code of ``gif --commit``, or 2 without ``--media gif``.
        """
        if args.media != "gif":
            print("--accept works with --media gif; reviewed video copies (--keep-copies) are not handled yet")
            return 2
        gif_args = argparse.Namespace(path=root, min_size=(args.min_size or 0) / 1e6, convert=False, commit=True,
                                      jobs=None, yes=args.yes, retry_failed=False, only=args.accept_gif)
        return GifCommand(directory).run(gif_args)
