"""Tests for byte-stuffing-aware JPEG scanning, XMP GContainer, and MPF rebuilding."""

from __future__ import annotations

import pytest

from apple_photos_to_android.jpeg_container import (
    FormatError,
    build_mpf,
    build_single_image_mpf,
    make_primary_xmp,
    parse_container_items,
    parse_mpf,
    scan_jpeg,
    segment_payload,
    validate_motion_video,
)


def test_scan_jpeg_entropy_stuffing_and_restart_markers() -> None:
    sos = b"\xff\xda\x00\x08\x01\x01\x00\x00\x3f\x00"
    entropy = b"A" * (2 * 1024 * 1024) + b"\xff\x00B\xff\xd0C\xff\xd9"
    # Embedded false EOI sequence preceded by FF00 is ignored; true EOI ends the JPEG.
    payload = b"\xff\xd8" + sos + b"X" * 1024 + b"\xff\x00\xd9" + entropy[1024:] + b"TRAILER"
    span = scan_jpeg(payload)
    assert span.end == len(payload) - len(b"TRAILER")


def test_scan_jpeg_rejects_truncated_and_missing_eoi() -> None:
    with pytest.raises(FormatError, match="JPEG SOI not found"):
        scan_jpeg(b"NOT_A_JPEG")
    with pytest.raises(FormatError, match="no EOI"):
        scan_jpeg(b"\xff\xd8\xff\xe0\x00\x04\x00\x00")


def test_mpf_and_gcontainer_roundtrip() -> None:
    xml = make_primary_xmp(1234, video_length=5678, compatibility="oppo")
    items = parse_container_items(xml)
    assert [i["semantic"] for i in items] == ["Primary", "GainMap", "MotionPhoto"]
    assert items[1]["length"] == "1234"
    assert items[2]["length"] == "5678"

    mpf_seg = build_mpf(primary_size=2000, gain_size=500, mpf_marker_start=100)
    jpeg = b"\xff\xd8" + b"\xff\xe0" + b"\x00\x60" + b"X" * 94 + mpf_seg
    span = scan_jpeg(jpeg + b"\xff\xd9")
    parsed = parse_mpf(jpeg + b"\xff\xd9", span.segments[-1])
    assert parsed["tiff_start"] == 108
    entries = parsed["entries"]
    assert isinstance(entries, list) and len(entries) == 2
    assert entries[0]["size"] == 2000
    assert entries[1]["size"] == 500
    assert 108 + entries[1]["offset"] == 2000

    single_mpf = build_single_image_mpf(999)
    single_jpg = b"\xff\xd8" + single_mpf + b"\xff\xd9"
    parsed_single = parse_mpf(single_jpg, scan_jpeg(single_jpg).segments[0])
    assert parsed_single["entries"][0]["size"] == 999  # type: ignore[index]


def test_validate_motion_video_boxes() -> None:
    valid_mp4 = b"\x00\x00\x00\x0cftypisom\x00\x00\x00\x08moov\x00\x00\x00\x08mdat"
    assert validate_motion_video(valid_mp4, "video/mp4") == (b"ftyp", b"moov", b"mdat")
    valid_mov = b"\x00\x00\x00\x08wide\x00\x00\x00\x08moov\x00\x00\x00\x08mdat"
    assert validate_motion_video(valid_mov, "video/quicktime") == (b"wide", b"moov", b"mdat")

    with pytest.raises(FormatError, match="missing a top-level ftyp"):
        validate_motion_video(valid_mov, "video/mp4")
    with pytest.raises(FormatError, match="unsupported Motion Photo MIME"):
        validate_motion_video(valid_mp4, "video/webm")
    assert (
        segment_payload(
            b"\xff\xd8\xff\xe1\x00\x04AB\xff\xd9",
            scan_jpeg(b"\xff\xd8\xff\xe1\x00\x04AB\xff\xd9").segments[0],
        )
        == b"AB"
    )
