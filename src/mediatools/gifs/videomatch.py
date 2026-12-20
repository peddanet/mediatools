"""Tell whether an existing video shows the same animation as a GIF (since 1.32.0)."""
from __future__ import annotations

import re
import subprocess  # nosec B404 - only the type of the runner's result
from collections.abc import Callable

Runner = Callable[[list[str]], subprocess.CompletedProcess]


class VideoMatch:
    """Compare a GIF with a video that may stand for it.

    A video made from a GIF often has a fixed frame rate: it repeats GIF
    frames until each frame's display time is filled, so it has more frames
    than the GIF (e.g. 153 at 30/s for 64 GIF frames of 0.08 s). What must
    agree is the playing time and the pictures: the GIF is resampled to the
    video's frame rate and both are compared frame by frame with SSIM
    (structural similarity, 0..1; 1 = equal). Comparing a few seek points
    instead is not reliable: seeking lands on neighbouring GIF frames.

    Attributes:
        ffmpeg: ffmpeg executable.
        ffprobe: ffprobe executable.
        run: Runner of the commands.
    """

    MIN_SSIM = 0.90
    """Smallest mean SSIM of a video that shows the GIF's pictures."""

    def __init__(self, ffmpeg: str, ffprobe: str, run: Runner):
        """Store the executables and the runner.

        Args:
            ffmpeg: ffmpeg executable.
            ffprobe: ffprobe executable.
            run: Runner of the commands (abort-aware, quiet).
        """
        self.ffmpeg = ffmpeg
        self.ffprobe = ffprobe
        self.run = run

    def duration(self, path: str) -> float:
        """Playing time of a file.

        Args:
            path: GIF or video.

        Returns:
            Seconds, 0.0 if unknown.
        """
        out = self.run([self.ffprobe, "-v", "error", "-show_entries", "format=duration",
                        "-of", "csv=p=0", path]).stdout.strip()
        try:
            return float(out)
        except ValueError:
            return 0.0

    def rate(self, path: str) -> str:
        """Frame rate of the first video stream as ffmpeg writes it.

        Args:
            path: Video.

        Returns:
            For example ``30/1``; ``25/1`` if unknown.
        """
        out = self.run([self.ffprobe, "-v", "error", "-select_streams", "v:0", "-show_entries",
                        "stream=r_frame_rate", "-of", "csv=p=0", path]).stdout.strip()
        return out if re.fullmatch(r"\d+/[1-9]\d*", out) and not out.startswith("0/") else "25/1"

    def similarity(self, gif: str, video: str, size: tuple[int, int]) -> float:
        """Mean SSIM of the GIF, resampled to the video's frame rate, and the video.

        Args:
            gif: The GIF.
            video: The video.
            size: Width and height of the video; the GIF is scaled to it
                (the encoder pads odd sizes by one pixel).

        Returns:
            Mean SSIM over all compared frames, 0.0 if it cannot be measured.
        """
        width, height = size
        graph = (f"[0:v]fps={self.rate(video)},format=yuv420p,scale={width}:{height}[a];"
                 f"[1:v]format=yuv420p,scale={width}:{height}[b];[a][b]ssim")
        result = self.run([self.ffmpeg, "-nostdin", "-hide_banner", "-i", gif, "-i", video,
                           "-filter_complex", graph, "-f", "null", "-"])
        found = re.findall(r"SSIM .*All:([0-9.]+)", result.stderr)
        return float(found[-1]) if result.returncode == 0 and found else 0.0
