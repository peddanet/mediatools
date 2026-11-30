"""Encode one animated GIF as an AV1 video and check the result."""
from __future__ import annotations

import contextlib
import os
import re
import subprocess  # nosec B404 - runs ffmpeg/ffprobe with argument lists, never a shell


class GifConverter:
    """Turns ``x.gif`` into ``x.mp4`` with SVT-AV1 4:2:0 CRF 30.

    The settings come from the comparison of November 2026: AV1 4:2:0 CRF
    30 kept the look of the GIFs (it smooths their dither noise) at 2-9 %
    of their size. Every frame keeps its own display time
    (``-fps_mode passthrough``); an odd width or height is padded by one
    pixel. ``fps-num=25`` only tells the rate control what to expect: SVT-AV1
    refuses the 100 fps that GIF time stamps can look like.

    A result counts only if it decodes, has as many frames as the GIF and
    is smaller than the GIF. GIFs with transparent pixels are not converted:
    MP4 video has no transparency.

    Attributes:
        ffmpeg: ffmpeg executable.
        ffprobe: ffprobe executable.
        timeout: Time limit of one ffmpeg run in seconds.
    """

    CODEC = ["-c:v", "libsvtav1", "-preset", "6", "-crf", "30", "-pix_fmt", "yuv420p",
             "-svtav1-params", "fps-num=25:fps-den=1"]
    PAD = "pad=ceil(iw/2)*2:ceil(ih/2)*2"
    LABEL = "AV1 4:2:0 CRF 30"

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

    def _run(self, cmd: list[str]) -> subprocess.CompletedProcess:
        """Run a command quietly.

        Args:
            cmd: Argument list.

        Returns:
            The finished process (output captured as text).
        """
        return subprocess.run(cmd, capture_output=True, text=True, timeout=self.timeout,  # nosec B603
                              check=False)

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

    def convert(self, gif: str, target: str) -> tuple[bool, str]:
        """Encode a GIF and keep the video only if it passes every check.

        The video is written to a temporary name next to ``target`` and
        renamed only after the checks.

        Args:
            gif: Source GIF.
            target: Path of the video (``x.mp4``).

        Returns:
            ``(True, "")`` or ``(False, reason)``; the reason starts with
            ``transparent``, ``larger`` or ``failed``.
        """
        if self.transparent(gif):
            return False, "transparent: MP4 video cannot keep transparent pixels"
        tmp = os.path.join(os.path.dirname(target), f".{os.path.basename(target)}.gifconv-{os.getpid()}")
        try:
            result = self._run([self.ffmpeg, "-nostdin", "-y", "-hide_banner", "-v", "error", "-i", gif,
                                "-map", "0:v:0", "-an", "-vf", self.PAD, "-fps_mode", "passthrough",
                                "-movflags", "+faststart", *self.CODEC, "-f", "mp4", tmp])
            if result.returncode != 0 or not os.path.exists(tmp):
                last = (result.stderr.strip().splitlines() or ["no output"])[-1]
                return False, f"failed: ffmpeg: {last[:160]}"
            want = self.packets(gif)
            got = self.decoded_frames(tmp)
            if not got or got != want:
                return False, f"failed: video has {got} decodable frame(s), the GIF {want}"
            before, after = os.path.getsize(gif), os.path.getsize(tmp)
            if after >= before:
                return False, f"larger: video not smaller than the GIF ({before / 1e6:.1f} MB -> {after / 1e6:.1f} MB)"
            os.replace(tmp, target)
            return True, ""
        except subprocess.TimeoutExpired:
            return False, f"failed: ffmpeg took longer than {self.timeout} s"
        finally:
            with contextlib.suppress(FileNotFoundError):
                os.remove(tmp)
