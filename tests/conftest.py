"""Shared pytest fixtures and synthetic media helpers."""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest
from PIL import Image

from apple_photos_to_android.workflow import resolve_executable


@pytest.fixture(scope="session")
def tools() -> dict[str, str]:
    """Resolve external exiftool, ultrahdr_app, and ffmpeg binaries for integration tests."""
    return {
        "exiftool": resolve_executable("exiftool", "EXIFTOOL"),
        "ultrahdr_app": resolve_executable("ultrahdr_app", "ULTRAHDR_APP"),
        "ffmpeg": resolve_executable("ffmpeg", "FFMPEG"),
    }


def make_synthetic_mp4(
    path: Path,
    ffmpeg: str,
    *,
    duration: float = 0.8,
    fps: int = 30,
    with_audio: bool = True,
    mov_container: bool = False,
) -> Path:
    """Create a real playable H.264 (+ optional AAC/PCM) video via FFmpeg."""
    if shutil.which(ffmpeg) is None and not Path(ffmpeg).is_file():
        raise FileNotFoundError(ffmpeg)
    cmd = [
        ffmpeg,
        "-nostdin",
        "-y",
        "-v",
        "error",
        "-f",
        "lavfi",
        "-i",
        f"testsrc2=s=64x48:r={fps}:d={duration}",
    ]
    if with_audio:
        cmd += ["-f", "lavfi", "-i", f"sine=f=440:r=44100:d={duration}"]
    cmd += [
        "-c:v",
        "libx264",
        "-pix_fmt",
        "yuv420p",
        "-color_primaries",
        "bt709",
        "-color_trc",
        "bt709",
        "-colorspace",
        "bt709",
    ]
    if with_audio:
        cmd += ["-c:a", "pcm_s16le" if mov_container else "aac"]
    if not mov_container:
        cmd += ["-movflags", "+faststart"]
    cmd.append(str(path))
    subprocess.run(cmd, check=True, capture_output=True, timeout=60)
    return path


def make_exif_bytes(dt: str = "2026:10:14 12:30:00") -> bytes:
    """Build valid baseline EXIF bytes with Make/Model/DateTimeOriginal."""
    exif = Image.Exif()
    exif[0x010F] = "Apple"
    exif[0x0110] = "Synthetic Phone"
    exif[0x9003] = dt
    exif[0x9004] = dt
    return exif.tobytes()
