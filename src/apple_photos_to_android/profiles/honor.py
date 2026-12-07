"""HONOR / MagicOS v2 LIVE footer moving-photo compatibility profile."""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from ..jpeg_container import (
    FormatError,
    ensure_ultrahdr_container,
    scan_jpeg,
    validate_motion_video,
)
from ..workflow import fail
from . import DeviceProfile


@dataclass(frozen=True)
class HonorMotion:
    """Parsed layout of an HONOR MagicOS v2 moving-photo footer."""

    video_start: int
    video_end: int
    cover_frame: int
    autoplay_start_ms: int
    autoplay_duration_ms: int


def parse_honor_motion(data: bytes) -> HonorMotion:
    """Parse and bounds-check an HONOR 60-byte v2 LIVE footer and embedded MP4."""
    if len(data) < 60:
        raise FormatError("HONOR footer is truncated")
    fields = [data[-60 + i : -60 + i + 20] if i < 40 else data[-20:] for i in (0, 20, 40)]
    patterns = (rb"v2_f(\d+) *", rb"(\d+):(\d+) *", rb"LIVE_(\d+) *")
    matches = [re.fullmatch(p, f) for p, f in zip(patterns, fields, strict=True)]
    if not all(matches):
        raise FormatError("invalid HONOR v2 60-byte footer")
    assert matches[0] is not None and matches[1] is not None and matches[2] is not None
    cover = int(matches[0][1])
    start_ms, duration_ms = map(int, matches[1].groups())
    length = int(matches[2][1]) - 20
    end = len(data) - 60
    start = end - length
    if length <= 0 or start < 0:
        raise FormatError("HONOR LIVE length is out of bounds")
    video = data[start:end]
    if video[4:8] != b"ftyp":
        raise FormatError("HONOR LIVE offset does not point to MP4 ftyp")
    validate_motion_video(video, "video/mp4")
    return HonorMotion(start, end, cover, start_ms, duration_ms)


def inspect_video_timing(
    video_path: str | Path, ffmpeg: str, timestamp_us: int
) -> tuple[int, int, int]:
    """Select the nearest cover frame and a bounded 1s preview window around timestamp_us."""
    if timestamp_us < 0:
        raise ValueError("HONOR requires the actual Apple still-image timestamp")
    result = subprocess.run(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "info",
            "-i",
            str(video_path),
            "-map",
            "0:v:0",
            "-vf",
            "showinfo",
            "-an",
            "-f",
            "null",
            "-",
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=300,
    )
    if result.returncode:
        raise ValueError("cannot decode HONOR motion video: " + result.stdout[-1000:])
    frames = [
        (int(n), float(t))
        for n, t in re.findall(
            r"\bn:\s*(\d+)\s+pts:\s*-?\d+\s+pts_time:([\d.eE+-]+)",
            result.stdout,
        )
    ]
    if not frames or any(frames[i][1] >= frames[i + 1][1] for i in range(len(frames) - 1)):
        raise ValueError("missing or non-monotonic video frame timestamps")
    target = timestamp_us / 1_000_000
    step = frames[-1][1] - frames[-2][1] if len(frames) > 1 else 1 / 30
    duration = frames[-1][1] + step
    if target < frames[0][1] - 0.001 or target >= duration:
        raise ValueError("Apple cover timestamp is outside prepared motion video")
    cover = min(frames, key=lambda item: abs(item[1] - target))[0]
    window = min(1000, max(1, round(duration * 1000)))
    begin = max(0, min(round(target * 1000) - window // 2, round(duration * 1000) - window))
    return cover, begin, window


def _append_honor_footer(
    still_bytes: bytes,
    video: bytes,
    cover_frame: int,
    autoplay_start_ms: int,
    autoplay_duration_ms: int,
) -> bytes:
    validate_motion_video(video, "video/mp4")
    if video[4:8] != b"ftyp":
        raise ValueError("HONOR profile requires an MP4 beginning with ftyp")
    if cover_frame < 0 or autoplay_start_ms < 0 or autoplay_duration_ms <= 0:
        raise ValueError("invalid HONOR cover/playback timing")
    fields = [
        f"v2_f{cover_frame}",
        f"{autoplay_start_ms}:{autoplay_duration_ms}",
        f"LIVE_{len(video) + 20}",
    ]
    if any(len(field) > 20 for field in fields):
        raise ValueError("HONOR footer field exceeds 20 bytes")
    result = still_bytes + video + "".join(field.ljust(20) for field in fields).encode("ascii")
    parsed = parse_honor_motion(result)
    if parsed.video_start != len(still_bytes):
        raise FormatError("HONOR video offset changed during assembly")
    return result


def merge_honor_motion(
    ultrahdr: bytes,
    video: bytes,
    cover_frame: int,
    autoplay_start_ms: int,
    autoplay_duration_ms: int,
) -> bytes:
    """Attach an MP4 and 60-byte v2 LIVE footer to a static Ultra HDR container."""
    still = ensure_ultrahdr_container(ultrahdr, compatibility="standard")
    return _append_honor_footer(still, video, cover_frame, autoplay_start_ms, autoplay_duration_ms)


def merge_honor_sdr_motion(
    primary: bytes,
    video: bytes,
    cover_frame: int,
    autoplay_start_ms: int,
    autoplay_duration_ms: int,
) -> bytes:
    """Attach an MP4 and 60-byte v2 LIVE footer to a clean SDR JPEG."""
    if scan_jpeg(primary).end != len(primary):
        raise FormatError("SDR still has an existing trailer or gain map")
    return _append_honor_footer(
        primary, video, cover_frame, autoplay_start_ms, autoplay_duration_ms
    )


class HonorProfile(DeviceProfile):
    """HONOR / MagicOS moving-photo compatibility profile (experimental)."""

    name = "honor"
    display_name = "HONOR / MagicOS (Ultra HDR + v2 LIVE Footer, experimental)"
    status = "experimental"
    summary = (
        "Retains static ISO 21496-1 / GContainer Ultra HDR and appends an MP4 plus HONOR's "
        "60-byte v2 LIVE footer calibrated to decoded frame timestamps."
    )
    naming_style = "underscored"
    requires_still_timestamp = True
    requires_mp4_video = True

    def assemble_hdr_still(self, ultrahdr: bytes) -> bytes:
        return ensure_ultrahdr_container(ultrahdr, compatibility="standard")

    def _compute_timing(
        self, video_path: Path, video_mime: str, presentation_timestamp_us: int, ffmpeg: str | None
    ) -> tuple[int, int, int]:
        if video_mime != "video/mp4":
            raise ValueError("HONOR requires normalized MP4; MOV copy is unsupported")
        if not ffmpeg:
            raise ValueError("HONOR profile requires FFmpeg to inspect decoded frame timestamps")
        return inspect_video_timing(video_path, ffmpeg, presentation_timestamp_us)

    def assemble_hdr_motion(
        self,
        ultrahdr: bytes,
        video_path: Path,
        video_mime: str,
        presentation_timestamp_us: int,
        ffmpeg: str | None,
    ) -> bytes:
        cover, begin, window = self._compute_timing(
            video_path, video_mime, presentation_timestamp_us, ffmpeg
        )
        return merge_honor_motion(ultrahdr, video_path.read_bytes(), cover, begin, window)

    def assemble_sdr_motion(
        self,
        primary_jpeg: bytes,
        video_path: Path,
        video_mime: str,
        presentation_timestamp_us: int,
        ffmpeg: str | None,
    ) -> bytes:
        cover, begin, window = self._compute_timing(
            video_path, video_mime, presentation_timestamp_us, ffmpeg
        )
        return merge_honor_sdr_motion(primary_jpeg, video_path.read_bytes(), cover, begin, window)

    def extract_motion_video(self, data: bytes, *, is_hdr: bool) -> bytes:
        primary = scan_jpeg(data)
        motion = parse_honor_motion(data)
        end = scan_jpeg(data, primary.end).end if is_hdr else primary.end
        if motion.video_start != end:
            fail("MOTION_BOUNDARY_INVALID", "unexpected private block in generated HONOR output")
        return data[motion.video_start : motion.video_end]

    def verify_hdr_trailing(
        self, data: bytes, gain_end: int
    ) -> tuple[int, list[str], list[str]] | None:
        if not data[-20:].startswith(b"LIVE_"):
            return None
        motion = parse_honor_motion(data)
        errors: list[str] = []
        if motion.video_start != gain_end:
            errors.append("HONOR generated profile has unexpected private data before video")
        warnings = ["HONOR native v2 motion envelope; verify HDR/motion/audio on target device"]
        return motion.video_end - motion.video_start, errors, warnings
