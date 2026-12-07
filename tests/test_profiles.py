"""Tests for pluggable DeviceProfile registry and vendor profile implementations."""

from __future__ import annotations

import io
from pathlib import Path

import pytest
from PIL import Image, ImageCms

from apple_photos_to_android.jpeg_container import scan_jpeg
from apple_photos_to_android.profiles import (
    get_profile,
    list_profiles,
    register_profile,
    unregister_profile,
)
from apple_photos_to_android.profiles.standard import StandardProfile


def _make_minimal_jpeg() -> bytes:
    buf = io.BytesIO()
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (32, 24), (40, 80, 120)).save(buf, "JPEG", quality=95, icc_profile=icc)
    return buf.getvalue()


def test_builtin_profiles_registered() -> None:
    names = {p.name for p in list_profiles()}
    assert {"standard", "oppo", "honor"} <= names
    assert get_profile("standard").format_basename("IMG", "20261014123000") == "IMG_20261014_123000"
    assert get_profile("oppo").format_basename("IMG", "20261014123000") == "IMG20261014123000"
    assert get_profile("honor").format_basename("VID", "20261014123000") == "VID_20261014_123000"


def test_sdr_motion_assembly_and_extraction(tmp_path: Path) -> None:
    jpg = _make_minimal_jpeg()
    video = b"\x00\x00\x00\x0cftypisom\x00\x00\x00\x08moov\x00\x00\x00\x08mdat"
    vid_path = tmp_path / "motion.mp4"
    vid_path.write_bytes(video)

    std = get_profile("standard")
    out_std = std.assemble_sdr_motion(jpg, vid_path, "video/mp4", 123456, None)
    assert std.extract_motion_video(out_std, is_hdr=False) == video

    oppo = get_profile("oppo")
    out_oppo = oppo.assemble_sdr_motion(jpg, vid_path, "video/mp4", 123456, None)
    assert oppo.extract_motion_video(out_oppo, is_hdr=False) == video
    assert b'OpCamera:MotionPhotoOwner="oplus"' in out_oppo
    assert scan_jpeg(out_oppo).end == len(out_oppo) - len(video)


def test_dynamic_custom_profile_registration() -> None:
    class MockVendorProfile(StandardProfile):
        name = "mockvendor"
        display_name = "Mock Vendor (Test Plugin)"
        status = "community"
        summary = "Synthetic plugin profile for testing."
        naming_style = "compact"

    register_profile(MockVendorProfile())
    try:
        prof = get_profile("mockvendor")
        assert prof.display_name == "Mock Vendor (Test Plugin)"
        assert prof.format_basename("IMG", "20261014123000") == "IMG20261014123000"
        with pytest.raises(ValueError, match="already registered"):
            register_profile(MockVendorProfile())
    finally:
        unregister_profile("mockvendor")

    with pytest.raises(ValueError, match="unknown target profile"):
        get_profile("mockvendor")
