"""Standard Android Ultra HDR + Motion Photo 1.0 compatibility profile."""

from __future__ import annotations

from pathlib import Path

from ..jpeg_container import (
    ensure_ultrahdr_container,
    find_mpf_segment,
    find_xmp_segment,
    merge_motion_photo,
    merge_sdr_motion_photo,
    parse_container_items,
    parse_mpf,
    scan_jpeg,
    validate_motion_video,
    xmp_xml,
)
from ..workflow import fail
from . import DeviceProfile


class StandardProfile(DeviceProfile):
    """Android Ultra HDR (ISO 21496-1 + GContainer) and Motion Photo 1.0 profile."""

    name = "standard"
    display_name = "Android Standard (Ultra HDR + Motion Photo 1.0)"
    status = "standard"
    summary = (
        "Standards-compliant Camera/GContainer XMP and two-image MPF for Google Photos, "
        "Pixel, Samsung, and generic Android galleries."
    )
    naming_style = "underscored"
    requires_still_timestamp = False
    requires_mp4_video = False
    _xmp_compat = "standard"

    def assemble_hdr_still(self, ultrahdr: bytes) -> bytes:
        return ensure_ultrahdr_container(ultrahdr, compatibility=self._xmp_compat)

    def assemble_hdr_motion(
        self,
        ultrahdr: bytes,
        video_path: Path,
        video_mime: str,
        presentation_timestamp_us: int,
        ffmpeg: str | None,
    ) -> bytes:
        _ = ffmpeg
        return merge_motion_photo(
            ultrahdr,
            video_path.read_bytes(),
            video_mime=video_mime,
            presentation_timestamp_us=presentation_timestamp_us,
            compatibility=self._xmp_compat,
        )

    def assemble_sdr_motion(
        self,
        primary_jpeg: bytes,
        video_path: Path,
        video_mime: str,
        presentation_timestamp_us: int,
        ffmpeg: str | None,
    ) -> bytes:
        _ = ffmpeg
        return merge_sdr_motion_photo(
            primary_jpeg,
            video_path.read_bytes(),
            video_mime=video_mime,
            presentation_timestamp_us=presentation_timestamp_us,
            compatibility=self._xmp_compat,
        )

    def extract_motion_video(self, data: bytes, *, is_hdr: bool) -> bytes:
        primary = scan_jpeg(data)
        items = parse_container_items(
            xmp_xml(data, find_xmp_segment(data, primary, require_container=True))
        )
        if items[-1]["semantic"] != "MotionPhoto":
            fail("MOTION_BOUNDARY_INVALID", "no MotionPhoto item in GContainer directory")
        length = int(items[-1]["length"])
        end = scan_jpeg(data, primary.end).end if is_hdr else primary.end
        if len(data) - length != end:
            fail("MOTION_BOUNDARY_INVALID", "MotionPhoto video offset mismatch")
        video = data[end:]
        validate_motion_video(video, items[-1]["mime"])
        return video

    def verify_generated_output(self, path: Path, *, route: str, has_video: bool) -> None:
        if route == "sdr_live" and has_video:
            data = path.read_bytes()
            span = scan_jpeg(data)
            mpf = parse_mpf(data, find_mpf_segment(data, span))
            entries = mpf["entries"]
            if len(entries) != 1 or entries[0]["size"] != span.end or entries[0]["offset"] != 0:
                fail("SDR_MPF_INVALID", "SDR motion photo must have one exact primary MPF entry")
