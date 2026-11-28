"""HEVC encoding with result validation."""
from __future__ import annotations

import os
import shutil
import signal
import subprocess
import threading
import time
from collections.abc import Callable

from mediatools.core.decodecheck import DecodeCheck
from mediatools.core.probe import MediaProbe


class HevcEncoder:
    """Encodes a video with ffmpeg/libx265 and validates the result.

    The output is accepted only if ffmpeg exits with 0, the file is not
    empty, it is at least :attr:`MIN_RATIO` of the input's size, it contains
    a video stream, it has at least as many streams of every type as the
    input (:meth:`lost_streams`), its duration matches the input within
    ``max(TOL_ABS, duration * TOL_REL)`` seconds and - with a
    :class:`DecodeCheck` set - the whole output decodes without a single
    error (:meth:`DecodeCheck.verify`; time limit
    ``max(VERIFY_MIN, duration * VERIFY_FACTOR)``). A
    suspiciously small output is typical of an input whose data could not
    be decoded: the encoder then writes almost nothing but grey frames.

    **Only the picture is re-encoded** (:attr:`KEEP_STREAMS`): all streams
    of the input are mapped (``-map 0``) and copied unchanged
    (``-c copy``) - every audio track, subtitle, chapter, data stream and
    cover picture - except the video streams that are not cover pictures
    (``-c:V libx265``). Without ``-map`` ffmpeg would keep only one stream
    per type and re-encode the audio. A stream the container cannot take
    makes ffmpeg fail; the original is then kept.

    **CPU use.** libx265 runs its own thread pool, which by default uses
    every logical CPU; ffmpeg's ``-threads`` does not limit it. Both the
    decoder (``-threads``) and the x265 pool (``-x265-params pools=N``) are
    therefore set to ``threads``, by default one less than the number of
    logical CPUs, so that one CPU stays free. In addition ffmpeg runs with
    the lowest CPU priority (``nice`` 19): it still uses every idle CPU,
    but yields at once when the user works, so the desktop stays
    responsive.

    **Frame timing.** The video is written with ``-fps_mode passthrough``
    (ffmpeg 5.1 or newer): every source frame is written once with its own
    time stamp. Without it, ffmpeg's MP4 muxer picks a constant frame rate
    from the stream's ``r_frame_rate``; for a variable-rate source with a
    time base of 1/90000 that is 90000 frames/s, and ffmpeg then inserts
    duplicates to fill every 1/90000 s. One 21 s clip became an encode of
    about 1.9 million frames that would have run for hours.

    **Watchdogs.** Two checks stop an encode that cannot finish in a
    reasonable time, keep the original and set :attr:`failure`:

    * *no progress*: the encoded position (``out_time``) advanced by less
      than :attr:`STALL_ADVANCE` seconds of video during the last
      :attr:`STALL_SECONDS` (10 min) - ffmpeg hangs or crawls;
    * *duplicated frames*: ffmpeg reports more than :attr:`DUP_MIN`
      duplicated frames and they are more than :attr:`DUP_SHARE` of all
      frames written - the frame-rate fault described above.

    A stopped ffmpeg gets SIGTERM and, if it is still running after
    :attr:`KILL_GRACE` seconds, SIGKILL.

    ffmpeg runs in its own session (process group): a Ctrl+C in the
    terminal reaches only mediatools, which decides whether the current
    encode finishes or is stopped with :meth:`abort`. Progress is read from
    ``-progress pipe:1``; ffmpeg's messages go to ``<dst>.ffmpeg.log``; the
    file is deleted after a validated encode and kept otherwise (its last
    lines are logged; the caller decides where it is kept).

    Attributes:
        crf: libx265 constant rate factor.
        preset: libx265 preset (speed against compression), e.g. ``medium``.
        threads: Decoder threads and size of the x265 thread pool.
        threads_given: ``threads`` as requested (``--threads``), or None for
            the default.
        niceness: Scheduling priority of ffmpeg (0 normal, 19 lowest).
        probe: :class:`MediaProbe` used for validation.
        log: Optional logger.
        decode: Trial decode of the output, or None (no decode check).
        ffmpeg: Name or path of the ffmpeg executable.
        process: Running ffmpeg process, if any.
        aborted: True after :meth:`abort` during the current encode.
        failure: Reason a watchdog stopped the current encode, else empty.
    """

    TOL_ABS = 1.0
    TOL_REL = 0.02
    MIN_RATIO = 0.02
    KEEP_STREAMS = True
    VERIFY_MIN = 600.0
    VERIFY_FACTOR = 2.0

    STALL_SECONDS = 600.0
    STALL_ADVANCE = 1.0
    DUP_MIN = 1000
    DUP_SHARE = 0.5
    KILL_GRACE = 10.0
    WATCH_INTERVAL = 5.0

    NICENESS = 19
    PRESETS = ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium", "slow",
               "slower", "veryslow")

    def __init__(self, crf: int = 28, threads: int | None = None,
                 probe: MediaProbe | None = None, logger=None, ffmpeg: str = "ffmpeg",
                 niceness: int = NICENESS, decode: DecodeCheck | None = None,
                 preset: str = "medium"):
        """Configure the encoder.

        Args:
            crf: libx265 constant rate factor (28 is the libx265 default).
            threads: Decoder threads and x265 pool size; None uses
                :meth:`default_threads`.
            probe: Probe for validation; a new one if None.
            logger: Optional :class:`logging.Logger`.
            ffmpeg: Name or path of the ffmpeg executable.
            niceness: Scheduling priority of ffmpeg (0 normal, 19 lowest).
            decode: Trial decode of the output, or None (no decode check).
            preset: libx265 preset; ``medium`` is the libx265 default.

        Raises:
            ValueError: For an unknown preset.
        """
        if preset not in self.PRESETS:
            raise ValueError(f"preset must be one of {self.PRESETS}")
        self.preset = preset
        self.decode = decode
        self.crf = crf
        self.niceness = niceness
        self.threads = threads if threads and threads > 0 else self.default_threads()
        self.threads_given = threads if threads and threads > 0 else None
        self.probe = probe or MediaProbe()
        self.log = logger
        self.ffmpeg = ffmpeg
        self.process: subprocess.Popen | None = None
        self.aborted = False
        self.failure = ""

    def clone(self) -> HevcEncoder:
        """Return an encoder with the same settings for a parallel slot.

        Returns:
            A new encoder without a running process.
        """
        return HevcEncoder(self.crf, self.threads, self.probe, self.log, self.ffmpeg,
                           self.niceness, self.decode, self.preset)

    @staticmethod
    def default_threads() -> int:
        """Return the default thread count: logical CPUs minus one.

        Returns:
            At least 1.
        """
        return max(1, (os.cpu_count() or 2) - 1)

    def command(self, src: str, dst: str) -> list[str]:
        """Build the ffmpeg argument list (no shell is involved).

        Args:
            src: Input video.
            dst: Output file.

        Returns:
            Argument list for :func:`subprocess.run`; prefixed with
            ``nice -n N`` when a niceness is set and ``nice`` is available.
        """
        prefix: list[str] = []
        nice = shutil.which("nice")
        if self.niceness > 0 and nice:
            prefix = [nice, "-n", str(self.niceness)]   # exec's ffmpeg: same process
        streams = (["-map", "0", "-c", "copy", "-c:V", "libx265"] if self.KEEP_STREAMS
                   else ["-vcodec", "libx265"])
        return prefix + [
            self.ffmpeg, "-nostdin", "-y", "-hide_banner", "-nostats",
            "-progress", "pipe:1", "-threads", str(self.threads), "-i", src,
            *streams, "-fps_mode", "passthrough", "-preset", self.preset, "-crf", str(self.crf),
            "-x265-params", f"pools={self.threads}", dst]

    def encode(self, src: str, dst: str,
               on_progress: Callable[[float], None] | None = None) -> bool:
        """Encode a video and validate the result.

        Args:
            src: Input video.
            dst: Output file (overwritten).
            on_progress: Called with the encoded fraction (0..1) of the file.

        Returns:
            True only for a validated result; False on error, abort or when a
            watchdog stopped ffmpeg (then :attr:`failure` names the reason).
        """
        cmd = self.command(src, dst)
        self._info("ffmpeg: %s", " ".join(cmd))
        duration = self.probe.duration(src) or 0.0
        log_path = dst + ".ffmpeg.log"
        self.aborted = False
        self.failure = ""
        with open(log_path, "w", encoding="utf-8", errors="replace") as ff_log:
            # own session: terminal signals do not reach ffmpeg directly
            with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                  stderr=ff_log, text=True, start_new_session=True) as proc:
                self.process = proc
                watch = _Progress(time.monotonic())
                done = threading.Event()
                guard = threading.Thread(target=self._watch, args=(proc, watch, done),
                                         name="ffmpeg-watchdog", daemon=True)
                guard.start()
                for line in proc.stdout or []:
                    self._progress_line(proc, watch, line, duration, on_progress)
                returncode = proc.wait()
                done.set()
                guard.join()
                self.process = None
        if self.aborted:
            self._info("encoding aborted, original kept: %s", src)
            return False
        if self.failure:
            self._error("ffmpeg stopped: %s, original kept: %s", self.failure, src)
            self._log_tail(log_path)
            return False
        if returncode != 0:
            self._error("ffmpeg exit code %i, original kept: %s", returncode, src)
            self._log_tail(log_path)
            return False
        if not os.path.isfile(dst) or os.path.getsize(dst) == 0:
            self._error("no output produced, original kept: %s", src)
            return False
        if not self.validate(src, dst):
            return False
        os.remove(log_path)
        return True

    # pylint: disable-next=too-many-arguments,too-many-positional-arguments
    def _progress_line(self, proc: subprocess.Popen, watch: _Progress, line: str,
                       duration: float, on_progress: Callable[[float], None] | None) -> None:
        """Evaluate one line of ffmpeg's ``-progress`` output.

        Args:
            proc: The running ffmpeg.
            watch: Progress state shared with the watchdog thread.
            line: ``key=value`` line.
            duration: Playing time of the input in seconds (0 if unknown).
            on_progress: Progress callback, or None.
        """
        key, _, value = line.strip().partition("=")
        if not value.isdigit():
            return
        if key == "out_time_us":
            watch.out_time = int(value) / 1e6
            if on_progress and duration > 0:
                on_progress(min(1.0, watch.out_time / duration))
        elif key == "frame":
            watch.frames = int(value)
        elif key == "dup_frames":
            dup = int(value)
            if dup > self.DUP_MIN and dup > watch.frames * self.DUP_SHARE and not self.failure:
                self._stop(proc, f"ffmpeg duplicated {dup} of {watch.frames} frames "
                                 f"(frame-rate fault of the source)")

    def _watch(self, proc: subprocess.Popen, watch: _Progress, done: threading.Event) -> None:
        """Stop ffmpeg when its encoded position does not advance (thread).

        Args:
            proc: The running ffmpeg.
            watch: Progress state, updated by the reading loop.
            done: Set when ffmpeg has ended.
        """
        while not done.wait(self.WATCH_INTERVAL):
            now = time.monotonic()
            if watch.out_time >= watch.mark_time + self.STALL_ADVANCE:
                watch.mark(now)
            elif now - watch.mark_clock >= self.STALL_SECONDS and not self.failure:
                self._stop(proc, f"no progress for {self.STALL_SECONDS / 60:g} min "
                                 f"(position {watch.out_time:.1f} s)")
                return

    def _stop(self, proc: subprocess.Popen, reason: str) -> None:
        """Stop ffmpeg for a watchdog: SIGTERM, SIGKILL after a grace period.

        Args:
            proc: The running ffmpeg.
            reason: Stored in :attr:`failure`.
        """
        self.failure = reason
        for sig in (signal.SIGTERM, signal.SIGKILL):
            try:
                os.killpg(proc.pid, sig)
            except ProcessLookupError:
                return
            try:
                proc.wait(timeout=self.KILL_GRACE)
                return
            except subprocess.TimeoutExpired:
                continue

    def abort(self) -> None:
        """Stop a running encode (SIGTERM to ffmpeg's process group)."""
        proc = self.process
        if proc is None or proc.poll() is not None:
            return
        self.aborted = True
        try:
            os.killpg(proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass

    def _log_tail(self, log_path: str, lines: int = 8) -> None:
        """Log the last lines of ffmpeg's message file.

        Args:
            log_path: ffmpeg message file.
            lines: Number of lines to log.
        """
        try:
            with open(log_path, encoding="utf-8", errors="replace") as handle:
                tail = handle.read().splitlines()[-lines:]
        except OSError:
            return
        for text in tail:
            self._error("ffmpeg: %s", text)

    def validate(self, src: str, dst: str) -> bool:
        """Check size, video stream, duration and decodability of the output.

        Args:
            src: Input video.
            dst: Encoded output.

        Returns:
            True if the output is at least :attr:`MIN_RATIO` of the input,
            has a video stream, a matching duration (or the duration of
            either file cannot be determined) and - with a decode check -
            decodes completely without errors.
        """
        try:
            in_size, out_size = os.path.getsize(src), os.path.getsize(dst)
        except OSError:
            in_size = out_size = 0                   # sizes unknown: not compared
        if in_size > 0 and out_size < in_size * self.MIN_RATIO:
            self._error("output only %.2f %% of the source (minimum %.0f %%), original kept: %s",
                        100 * out_size / in_size, 100 * self.MIN_RATIO, src)
            return False
        if not self.probe.has_video(dst):
            self._error("output has no video stream, original kept: %s", src)
            return False
        lost = self.lost_streams(src, dst)
        if lost:
            self._error("output lost stream(s) (%s), original kept: %s", lost, src)
            return False
        d_in, d_out = self.probe.duration(src), self.probe.duration(dst)
        if d_in is None or d_out is None:
            self._info("duration unknown (in=%s, out=%s), not compared", d_in, d_out)
        elif abs(d_in - d_out) > max(self.TOL_ABS, d_in * self.TOL_REL):
            self._error("duration mismatch (in=%.2fs, out=%.2fs), original kept: %s",
                        d_in, d_out, src)
            return False
        if self.decode is not None:
            limit = max(self.VERIFY_MIN, (d_out or 0.0) * self.VERIFY_FACTOR)
            started = time.monotonic()
            problem = self.decode.verify(dst, limit, self.niceness)
            if problem is not None:
                self._error("output failed the full decode (%s), original kept: %s", problem, src)
                return False
            self._info("output decoded completely without errors in %.0f s",
                       time.monotonic() - started)
        self._info("output validated (in=%s s, out=%s s)", d_in, d_out)
        return True

    def lost_streams(self, src: str, dst: str) -> str:
        """Compare the streams of input and output by type.

        Every audio, subtitle, data and attachment stream must arrive in
        the output, and as many video streams (cover pictures included).

        Args:
            src: Input video.
            dst: Encoded output.

        Returns:
            Description of what is missing (e.g. ``audio 2 -> 1``), or empty
            if nothing is missing or the probe cannot count streams (then
            the comparison is skipped and logged).
        """
        count = getattr(self.probe, "stream_counts", None)
        if count is None or not self.KEEP_STREAMS:
            return ""
        before, after = count(src), count(dst)
        if before is None or after is None:
            self._info("streams not compared (in=%s, out=%s)", before, after)
            return ""
        return ", ".join(f"{kind} {number} -> {after.get(kind, 0)}"
                         for kind, number in sorted(before.items())
                         if after.get(kind, 0) < number)

    def _info(self, *args) -> None:
        """Log details at DEBUG level (log file only) if a logger is set.

        Args:
            *args: Format string and arguments for :meth:`logging.Logger.debug`.
        """
        if self.log:
            self.log.debug(*args)

    def _error(self, *args) -> None:
        """Log at ERROR level if a logger is set.

        Args:
            *args: Format string and arguments for :meth:`logging.Logger.error`.
        """
        if self.log:
            self.log.error(*args)


class _Progress:
    """Encoded position of a running ffmpeg, shared with the watchdog.

    Attributes:
        out_time: Encoded position in seconds (``out_time_us``).
        frames: Frames written so far (``frame``).
        mark_time: Position at the last noted advance.
        mark_clock: Monotonic clock at the last noted advance.
    """

    def __init__(self, clock: float):
        """Start at position 0.

        Args:
            clock: Monotonic clock at the start of ffmpeg.
        """
        self.out_time = 0.0
        self.frames = 0
        self.mark_time = 0.0
        self.mark_clock = clock

    def mark(self, clock: float) -> None:
        """Note the current position as an advance.

        Args:
            clock: Monotonic clock now.
        """
        self.mark_time = self.out_time
        self.mark_clock = clock
