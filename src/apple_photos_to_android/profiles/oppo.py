"""OPPO / ColorOS ProXDR and O-Live Motion Photo compatibility profile."""

from __future__ import annotations

import struct
from pathlib import Path

from ..jpeg_container import scan_jpeg, segment_payload
from ..workflow import command, fail
from .standard import StandardProfile

OPPO_USER_COMMENT = b"oplus_12913213696\x00"


def set_oppo_user_comment(base_jpeg: Path, exiftool: str) -> None:
    """Write byte-exact OPlus EXIF UserComment without the 8-byte charset prefix.

    Calibrated against native ColorOS ProXDR Motion Photo captures where
    UserComment holds raw ASCII `oplus_12913213696\\0` as EXIF UNDEFINED bytes.
    """
    command(
        [
            exiftool,
            "-overwrite_original",
            "-EXIF:UserComment=oplus_12913213696",
            str(base_jpeg),
        ],
        timeout=60,
    )
    data = bytearray(base_jpeg.read_bytes())
    jpeg = scan_jpeg(data)
    exif_segments = [
        seg
        for seg in jpeg.segments
        if seg.marker == 0xE1 and segment_payload(data, seg).startswith(b"Exif\x00\x00")
    ]
    if len(exif_segments) != 1:
        fail(
            "OPPO_MARKER_WRITE_FAILED",
            f"expected one EXIF segment after OPPO marker write, found {len(exif_segments)}",
        )
    segment = exif_segments[0]
    tiff_start = segment.payload_start + 6
    tiff_end = segment.payload_end
    header = bytes(data[tiff_start : tiff_start + 4])
    if header == b"MM\x00\x2a":
        endian = ">"
    elif header == b"II\x2a\x00":
        endian = "<"
    else:
        fail("OPPO_MARKER_WRITE_FAILED", "OPPO EXIF marker write produced an invalid TIFF header")

    def find_entry(ifd_offset: int, wanted_tag: int) -> int:
        absolute = tiff_start + ifd_offset
        if absolute + 2 > tiff_end:
            fail("OPPO_MARKER_WRITE_FAILED", "EXIF IFD offset is out of bounds")
        count = struct.unpack_from(endian + "H", data, absolute)[0]
        for index in range(count):
            entry = absolute + 2 + index * 12
            if entry + 12 > tiff_end:
                fail("OPPO_MARKER_WRITE_FAILED", "EXIF IFD entry is truncated")
            if struct.unpack_from(endian + "H", data, entry)[0] == wanted_tag:
                return entry
        fail("OPPO_MARKER_WRITE_FAILED", f"EXIF tag 0x{wanted_tag:04x} was not found")

    ifd0_offset = struct.unpack_from(endian + "I", data, tiff_start + 4)[0]
    exif_pointer = find_entry(ifd0_offset, 0x8769)
    exif_ifd_offset = struct.unpack_from(endian + "I", data, exif_pointer + 8)[0]
    comment_entry = find_entry(exif_ifd_offset, 0x9286)
    tag_type, old_count = struct.unpack_from(endian + "HI", data, comment_entry + 2)
    if tag_type != 7 or old_count < len(OPPO_USER_COMMENT):
        fail(
            "OPPO_MARKER_WRITE_FAILED",
            "unexpected EXIF UserComment representation after ExifTool write",
        )
    value_offset = struct.unpack_from(endian + "I", data, comment_entry + 8)[0]
    value_start = tiff_start + value_offset
    if value_start + old_count > tiff_end:
        fail("OPPO_MARKER_WRITE_FAILED", "EXIF UserComment value is out of bounds")
    struct.pack_into(endian + "I", data, comment_entry + 4, len(OPPO_USER_COMMENT))
    data[value_start : value_start + old_count] = OPPO_USER_COMMENT + bytes(
        old_count - len(OPPO_USER_COMMENT)
    )
    base_jpeg.write_bytes(data)
    if not has_native_oppo_user_comment(base_jpeg):
        fail("OPPO_MARKER_WRITE_FAILED", "could not verify byte-exact OPPO EXIF UserComment marker")


def has_native_oppo_user_comment(path: Path) -> bool:
    """Return True if the JPEG primary EXIF segment carries the raw OPlus marker."""
    data = path.read_bytes()
    jpeg = scan_jpeg(data)
    for segment in jpeg.segments:
        payload = segment_payload(data, segment)
        if segment.marker == 0xE1 and payload.startswith(b"Exif\x00\x00"):
            return OPPO_USER_COMMENT in payload
    return False


class OppoProfile(StandardProfile):
    """OPPO / ColorOS ProXDR + Motion Photo compatibility profile."""

    name = "oppo"
    display_name = "OPPO / ColorOS (ProXDR + O-Live Motion Photo)"
    status = "calibrated"
    summary = (
        "Preserves two-image Ultra HDR MPF and GContainer while adding ColorOS GCamera/OpCamera "
        "XMP attributes, actual Apple still timestamp, and raw OPlus UserComment."
    )
    naming_style = "compact"
    requires_still_timestamp = True
    requires_mp4_video = False
    _xmp_compat = "oppo"

    def prepare_base_jpeg(self, base_jpeg: Path, *, has_video: bool, exiftool: str) -> None:
        if has_video:
            set_oppo_user_comment(base_jpeg, exiftool)

    def verify_generated_output(self, path: Path, *, route: str, has_video: bool) -> None:
        super().verify_generated_output(path, route=route, has_video=has_video)
        if has_video and not has_native_oppo_user_comment(path):
            fail("OPPO_MARKER_MISSING", "native OPPO EXIF UserComment marker is absent")
