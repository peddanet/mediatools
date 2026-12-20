"""Encode one animated GIF as an AV1 video and check the result."""
from __future__ import annotations

import contextlib
import os
import re
import subprocess  # nosec B404 - runs ffmpeg/ffprobe with argument lists, never a shell
import tempfile
import threading
from collections.abc import Callable

from mediatools.gifs.records import GifRecords
from mediatools.gifs.videomatch import VideoMatch

Progress = Callable[[float], None]


class GifConverter:
    """Turns ``x.gif`` into ``x.mp4`` with SVT-AV1 4:2:0 CRF 30.

    The settings come from the comparison of November 2026: AV1 4:2:0 CRF
    30 kept the look of the GIFs (it smooths their dither noise) at 2-9 %
    of their size. Every frame keeps its own display time
    (``-fps_mode passthrough``); an odd width or height is padded by one
    pixel. ``fps-num=25`` only tells the rate control what to expect: SVT-AV1
    refuses the 100 fps that GIF time stamps can look like.

    A result counts only if it decodes, has as many frames as the decoded
    GIF and is smaller than the GIF (an existing video is judged by size,
    playing time and pictures instead, :meth:`adopt`). GIFs with transparent pixels are not
    converted: MP4 video has no transparency.

    ffmpeg and ffprobe run in a session of their own, so a Ctrl+C in the
    terminal reaches only mediatools, which decides what happens
    (:meth:`abort`).

    Attributes:
        ffmpeg: ffmpeg executable.
        ffprobe: ffprobe executable.
        timeout: Time limit of one ffmpeg run in seconds.
    """

    CODEC = ["-c:v", "libsvtav1", "-preset", "6", "-crf", "30", "-pix_fmt", "yuv420p",
             "-svtav1-params", "fps-num=25:fps-den=1"]
    PAD = "pad=ceil(iw/2)*2:ceil(ih/2)*2"
    LABEL = "AV1 4:2:0 CRF 30"
    MIN_EDGE = 64                 # SVT-AV1 refuses a width or height below 64 pixels

    def __init__(self, ffmpeg: str = "ffmpeg", ffprobe: str = "ffprobe", timeout: int = 3600):
        """Store the executables.

        Args:
            ffmpeg: ffmpeg executable.
            ffprobe: ffprobe executable.
            timeout: Time limit of one ffmpeg run in seconds.
        """
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.timeout = timeout
        self.aborted = False
        self._procs: set[subprocess.Popen] = set()
        self._lock = threading.Lock()

    def _run(self, cmd: list[str]) -> subprocess.CompletedProcess:
        """Run a command quietly.

        Args:
            cmd: Argument list.

        Returns:
            The finished process (output captured as text).
        """
        if self.stopped():
            return subprocess.CompletedProcess(cmd, -9, "", "aborted")
        with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE,  # nosec B603
                              stdin=subprocess.DEVNULL, text=True, start_new_session=True) as proc:
            with self._lock:
                self._procs.add(proc)
                late = self.aborted
            if late:
                proc.kill()
            try:
                out, err = proc.communicate(timeout=self.timeout)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.communicate()
                raise
            finally:
                with self._lock:
                    self._procs.discard(proc)
        return subprocess.CompletedProcess(cmd, proc.returncode, out, err)

    def _run_progress(self, cmd: list[str], total: int, report: Progress) -> subprocess.CompletedProcess:
        """Run ffmpeg with ``-progress pipe:1`` and report the share of frames written.

        Args:
            cmd: Argument list; ffmpeg writes ``frame=N`` lines to stdout.
            total: Frames expected (packets of the GIF); 0 reports nothing.
            report: Called with the encoded share (0..1) of the frames.

        Returns:
            The finished process (stderr as text, stdout empty).

        Raises:
            subprocess.TimeoutExpired: If ffmpeg runs longer than :attr:`timeout`.
        """
        if self.stopped():
            return subprocess.CompletedProcess(cmd, -9, "", "aborted")
        with tempfile.TemporaryFile("w+", encoding="utf-8") as err, \
                subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=err,  # nosec B603
                                 stdin=subprocess.DEVNULL, text=True, start_new_session=True) as proc:
            with self._lock:
                self._procs.add(proc)
                late = self.aborted
            if late:
                proc.kill()
            expired = threading.Event()

            def expire() -> None:
                expired.set()
                proc.kill()

            watchdog = threading.Timer(self.timeout, expire)
            watchdog.start()
            try:
                for line in proc.stdout or ():
                    value = line[6:].strip() if line.startswith("frame=") else ""
                    if total and value.isdigit():
                        report(min(int(value) / total, 1.0))
                proc.wait()
            finally:
                watchdog.cancel()
                with self._lock:
                    self._procs.discard(proc)
            if expired.is_set():
                raise subprocess.TimeoutExpired(cmd, self.timeout)
            err.seek(0)
            text = err.read()
        return subprocess.CompletedProcess(cmd, proc.returncode, "", text)

    def stopped(self) -> bool:
        """Tell whether :meth:`abort` was called.

        Returns:
            True after an abort.
        """
        return self.aborted

    def abort(self) -> None:
        """Kill every running ffmpeg/ffprobe and refuse new ones.

        The GIFs in work end with the reason ``interrupted``; their
        temporary files are removed, nothing else is touched.
        """
        with self._lock:
            self.aborted = True
            procs = list(self._procs)
        for proc in procs:
            with contextlib.suppress(ProcessLookupError):
                proc.kill()

    def packets(self, path: str) -> int:
        """Count the frames of a file without decoding them.

        Args:
            path: GIF or video.

        Returns:
            Number of video packets, 0 if unknown.
        """
        out = self._run([self.ffprobe, "-v", "error", "-select_streams", "v:0", "-count_packets",
                         "-show_entries", "stream=nb_read_packets", "-of", "csv=p=0", path]).stdout
        return int(out.strip()) if out.strip().isdigit() else 0

    def decoded_frames(self, path: str) -> int:
        """Decode a video completely and count its frames.

        Args:
            path: Video.

        Returns:
            Number of decoded frames, 0 if it does not decode.
        """
        result = self._run([self.ffprobe, "-v", "error", "-select_streams", "v:0", "-count_frames",
                            "-show_entries", "stream=nb_read_frames", "-of", "csv=p=0", path])
        out = result.stdout.strip()
        return int(out) if result.returncode == 0 and out.isdigit() else 0

    def dimensions(self, path: str) -> tuple[int, int]:
        """Width and height of the first video stream.

        Args:
            path: GIF or video.

        Returns:
            ``(width, height)``, ``(0, 0)`` if unknown.
        """
        out = self._run([self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                         "stream=width,height", "-of", "csv=p=0:s=x", path]).stdout.strip()
        parts = out.split("x")
        if len(parts) == 2 and all(part.isdigit() for part in parts):
            return int(parts[0]), int(parts[1])
        return 0, 0

    def transparent(self, path: str) -> bool:
        """Tell whether any pixel of any frame is not fully opaque.

        Args:
            path: GIF.

        Returns:
            True if the alpha channel falls below 255 anywhere.
        """
        result = self._run([self.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-i", path, "-vf",
                            "format=rgba,alphaextract,signalstats,"
                            "metadata=print:key=lavfi.signalstats.YMIN:file=-", "-f", "null", "-"])
        values = [int(v) for v in re.findall(r"YMIN=(\d+)", result.stdout + result.stderr)]
        return any(v < 255 for v in values)

    STILL = "still: a single image (one frame, or all frames equal) - stays a GIF"
    """Reason of a GIF that shows only one image (since 1.31.0)."""

    def still(self, path: str) -> bool:
        """Tell whether a GIF shows only one image (since 1.31.0).

        Every frame is decoded and hashed (``ffmpeg -f framemd5``); the GIF
        is a still image if it has exactly one frame or all decoded frames
        are equal, whatever their display times. Exact, no threshold.

        Args:
            path: GIF.

        Returns:
            True for a still image; False otherwise and if it does not decode.
        """
        result = self._run([self.ffmpeg, "-nostdin", "-hide_banner", "-v", "error", "-i", path,
                            "-map", "0:v:0", "-f", "framemd5", "-"])
        hashes = {line.rsplit(",", 1)[-1].strip() for line in result.stdout.splitlines()
                  if line.strip() and not line.startswith("#")}
        return result.returncode == 0 and len(hashes) == 1

    def refusal(self, gif: str) -> str:
        """Reason why a GIF is not converted at all, or "".

        Args:
            gif: Source GIF.

        Returns:
            ``small: ...``, ``transparent: ...``, ``still: ...`` (since
            1.31.0), ``interrupted: ...`` or "".
        """
        width, height = self.dimensions(gif)
        if 0 < min(width, height) < self.MIN_EDGE:
            return f"small: {width}x{height} pixels, SVT-AV1 needs at least {self.MIN_EDGE}x{self.MIN_EDGE}"
        if self.transparent(gif):
            return "interrupted: stopped by the user" if self.stopped() else \
                "transparent: MP4 video cannot keep transparent pixels"
        if self.still(gif):
            return "interrupted: stopped by the user" if self.stopped() else self.STILL
        return ""

    def _encode(self, gif: str, tmp: str, report: Progress) -> str:
        """Encode to ``tmp`` and check the result.

        Progress: the encode covers 5-80 % (frames written of the GIF's
        packets), the frame count of the GIF 90 %, that of the video 100 %.

        Args:
            gif: Source GIF.
            tmp: Temporary video path.
            report: Called with the done share (0..1) of the whole conversion.

        Returns:
            "" if the video passed every check, else the reason.
        """
        result = self._run_progress([self.ffmpeg, "-nostdin", "-y", "-hide_banner", "-v", "error",
                                     "-progress", "pipe:1", "-nostats", "-i", gif,
                                     "-map", "0:v:0", "-an", "-vf", self.PAD, "-fps_mode", "passthrough",
                                     "-movflags", "+faststart", *self.CODEC, "-f", "mp4", tmp],
                                    self.packets(gif), lambda share: report(0.05 + 0.75 * share))
        if self.stopped():
            return "interrupted: stopped by the user"
        if result.returncode != 0 or not os.path.exists(tmp):
            last = (result.stderr.strip().splitlines() or ["no output"])[-1]
            return f"failed: ffmpeg: {last[:160]}"
        report(0.8)
        want = self.decoded_frames(gif)
        report(0.9)
        got = self.decoded_frames(tmp)
        if self.stopped():
            return "interrupted: stopped by the user"
        if not got or got != want:
            return f"failed: video has {got} decodable frame(s), the GIF {want}"
        before, after = os.path.getsize(gif), os.path.getsize(tmp)
        if after >= before:
            return f"larger: video not smaller than the GIF ({before / 1e6:.1f} MB -> {after / 1e6:.1f} MB)"
        return ""

    CHECKED = "taken: checked"
    """Start of the reason of a GIF whose existing ``x.mp4`` was checked and not adopted (since 1.30.0)."""

    UNREADABLE = f"{CHECKED}, the existing x.mp4 does not decode"
    """An existing ``x.mp4`` that is broken: replaced by the conversion (since 1.32.0)."""

    RESIZED = f"{CHECKED}, the existing x.mp4 has another size"
    """Start of the reason of an existing ``x.mp4`` of another size: the GIF
    is converted under a free name, the video stays (since 1.32.0)."""

    OLD_CHECK = re.compile(r"x\.mp4 (has \d+ frame|does not decode|is \d+x\d+ pixels)")
    """Reasons of 1.30.0 and 1.31.0 that 1.32.0 decides anew (frame count, broken, other size)."""

    def adopt(self, gif: str, video: str,  # pylint: disable=too-many-return-statements
              on_progress: Progress | None = None) -> str:
        """Check whether an existing ``x.mp4`` is this GIF's video (since 1.30.0).

        The GIF would be converted at all (not too small, not transparent, not
        a still image); the video decodes completely; its size is the GIF's
        (or the GIF's padded to even numbers, as the encoder does); it is
        smaller than the GIF; it plays as long as the GIF (at most one mean GIF
        frame time apart) and shows its pictures (mean SSIM of all frames at
        least :attr:`VideoMatch.MIN_SSIM`). Since 1.32.0 the frame count is not
        compared: a video with a fixed frame rate repeats GIF frames. Nothing
        is written.

        Args:
            gif: The GIF.
            video: The existing video.
            on_progress: Called with the done share (0..1), or None.

        Returns:
            "" if the video can stand for the GIF, else the reason: ``small: ...``,
            ``transparent: ...``, ``still: ...``, ``interrupted: ...``,
            :attr:`UNREADABLE`, :attr:`RESIZED` ``: ...`` or ``taken: checked, ...``.
        """
        report = on_progress or (lambda _share: None)
        reason = self.refusal(gif)
        if reason:
            return reason
        report(0.1)
        got = self.decoded_frames(video)
        report(0.4)
        if self.stopped():
            return "interrupted: stopped by the user"
        if not got:
            return self.UNREADABLE
        width, height = self.dimensions(gif)
        size = self.dimensions(video)
        if size not in ((width, height), (width + width % 2, height + height % 2)):
            return f"{self.RESIZED}: {size[0]}x{size[1]} pixels, the GIF {width}x{height}"
        if os.path.getsize(video) >= os.path.getsize(gif):
            return f"{self.CHECKED}, the existing x.mp4 is not smaller than the GIF"
        match = self.matcher()
        gif_time, video_time = match.duration(gif), match.duration(video)
        frame_time = gif_time / max(1, self.packets(gif))
        if abs(gif_time - video_time) > frame_time + 1e-3:
            return f"{self.CHECKED}, the existing x.mp4 plays {video_time:.2f} s, the GIF {gif_time:.2f} s"
        score = match.similarity(gif, video, size)
        report(0.9)
        if self.stopped():
            return "interrupted: stopped by the user"
        if score < VideoMatch.MIN_SSIM:
            return (f"{self.CHECKED}, the existing x.mp4 shows other pictures "
                    f"(SSIM {score:.2f}, needs {VideoMatch.MIN_SSIM:.2f})")
        return ""

    def matcher(self) -> VideoMatch:
        """Return the comparison of GIF and video, running through this converter (since 1.32.0).

        Returns:
            A :class:`VideoMatch` that stops with :meth:`abort`.
        """
        return VideoMatch(self.ffmpeg, self.ffprobe, self._run)

    @classmethod
    def fallback(cls, reason: str) -> str:
        """What to do when an existing ``x.mp4`` was not adopted (since 1.32.0).

        Args:
            reason: Result of :meth:`adopt`.

        Returns:
            ``replace`` (broken video: convert, the conversion takes its
            names), ``own`` (other size: convert under a free name, the video
            stays) or "" (keep the reason).
        """
        if reason == cls.UNREADABLE:
            return "replace"
        if reason.startswith(cls.RESIZED):
            return "own"
        return ""

    def make(self, gif: str, existing: str, on_progress: Progress | None = None) -> tuple[bool, str, str, str]:
        """Give a GIF its video: adopt an existing ``x.mp4`` or convert (since 1.32.0).

        Without an existing video the GIF is converted to ``x.mp4``. With one,
        it is checked (:meth:`adopt`); a broken video is overwritten by the
        conversion (its further names are left to the caller); for a video of
        another size the GIF is converted under the first free name
        (``x~2.mp4`` ...) and the video stays.

        Args:
            gif: The GIF.
            existing: The existing video, or "" for ``x.mp4``.
            on_progress: Called with the done share (0..1), or None.

        Returns:
            ``(ok, reason, video, how)``: ``how`` is ``adopted``, ``converted``,
            ``replaced`` or ``own``; ``video`` is the video that stands for the GIF.
        """
        if not existing:
            target = os.path.splitext(gif)[0] + ".mp4"
            return (*self.convert(gif, target, on_progress), target, "converted")
        reason = self.adopt(gif, existing, on_progress)
        if not reason:
            return True, "", existing, "adopted"
        how = self.fallback(reason)
        if how == "replace":
            return (*self.convert(gif, existing, on_progress), existing, "replaced")
        if how == "own":
            target = GifRecords.free_video_name(gif)
            return (*self.convert(gif, target, on_progress), target, "own")
        return False, reason, existing, ""

    def convert(self, gif: str, target: str, on_progress: Progress | None = None) -> tuple[bool, str]:
        """Encode a GIF and keep the video only if it passes every check.

        The video is written to a temporary name next to ``target`` and
        renamed only after the checks.

        Args:
            gif: Source GIF.
            target: Path of the video (``x.mp4``).
            on_progress: Called with the done share (0..1) while the GIF is
                checked, encoded and its video checked; None reports nothing.

        Returns:
            ``(True, "")`` or ``(False, reason)``; the reason starts with
            ``small``, ``transparent``, ``larger``, ``failed`` or ``interrupted``.
        """
        tmp = os.path.join(os.path.dirname(target), f".{os.path.basename(target)}.gifconv-{os.getpid()}")
        try:
            report = on_progress or (lambda _share: None)
            reason = self.refusal(gif)
            if not reason:
                report(0.05)
                reason = self._encode(gif, tmp, report)
            if reason:
                return False, reason
            os.replace(tmp, target)
            return True, ""
        except subprocess.TimeoutExpired:
            return False, f"failed: ffmpeg took longer than {self.timeout} s"
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.remove(tmp)
