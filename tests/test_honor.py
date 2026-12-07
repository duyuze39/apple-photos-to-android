"""Tests for HONOR v2 moving-photo footer assembly, timing inspection, and verification."""

from __future__ import annotations

from pathlib import Path

import pytest
from PIL import Image, ImageCms

from apple_photos_to_android.jpeg_container import FormatError, scan_jpeg
from apple_photos_to_android.profiles.honor import (
    inspect_video_timing,
    merge_honor_motion,
    merge_honor_sdr_motion,
    parse_honor_motion,
)
from apple_photos_to_android.verify import verify_bytes
from conftest import make_synthetic_mp4


def test_honor_sdr_motion_roundtrip_and_corruption_rejection(tmp_path: Path) -> None:
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    sdr_path = tmp_path / "sdr.jpg"
    Image.new("RGB", (64, 48), (100, 140, 180)).save(sdr_path, "JPEG", quality=95, icc_profile=icc)
    primary = sdr_path.read_bytes()
    video = b"\x00\x00\x00\x0cftypisom\x00\x00\x00\x08moov\x00\x00\x00\x08mdat"

    combo = merge_honor_sdr_motion(
        primary, video, cover_frame=12, autoplay_start_ms=100, autoplay_duration_ms=1000
    )
    motion = parse_honor_motion(combo)
    assert motion.video_start == len(primary)
    assert motion.video_end == len(combo) - 60
    assert motion.cover_frame == 12
    assert motion.autoplay_start_ms == 100
    assert motion.autoplay_duration_ms == 1000

    with pytest.raises(FormatError):
        parse_honor_motion(combo[:-1])
    with pytest.raises(FormatError):
        parse_honor_motion(combo[:-20] + b"LIVE_99999999999999 ")


@pytest.mark.integration
def test_honor_timing_and_ultrahdr_envelope(tmp_path: Path, tools: dict[str, str]) -> None:
    import subprocess

    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    base = tmp_path / "base.jpg"
    gain = tmp_path / "gain.jpg"
    cfg = tmp_path / "map.cfg"
    still = tmp_path / "still.jpg"
    Image.new("RGB", (64, 48), (80, 100, 130)).save(base, "JPEG", quality=95, icc_profile=icc)
    Image.linear_gradient("L").resize((16, 12)).save(gain, "JPEG", quality=95)
    cfg.write_text(
        "--maxContentBoost 4\n--minContentBoost 1\n--gamma 1\n"
        "--offsetSdr 0\n--offsetHdr 0\n--hdrCapacityMin 1\n"
        "--hdrCapacityMax 4\n--useBaseColorSpace 1\n",
        encoding="utf-8",
    )
    subprocess.run(
        [
            tools["ultrahdr_app"],
            "-m",
            "0",
            "-i",
            str(base),
            "-g",
            str(gain),
            "-f",
            str(cfg),
            "-z",
            str(still),
        ],
        check=True,
        capture_output=True,
    )

    mp4 = make_synthetic_mp4(tmp_path / "motion.mp4", tools["ffmpeg"], duration=1.0, fps=30)
    cover, begin, window = inspect_video_timing(mp4, tools["ffmpeg"], 400_000)
    assert cover in {11, 12, 13}
    assert begin >= 0
    assert 0 < window <= 1000

    with pytest.raises(ValueError, match="outside prepared motion video"):
        inspect_video_timing(mp4, tools["ffmpeg"], 99_000_000)

    combo = merge_honor_motion(still.read_bytes(), mp4.read_bytes(), cover, begin, window)
    gain_end = scan_jpeg(combo, scan_jpeg(combo).end).end
    parsed = parse_honor_motion(combo)
    assert parsed.video_start == gain_end
    report = verify_bytes(combo, ultrahdr_app=tools["ultrahdr_app"])
    assert report.valid, report.errors
    assert report.video_bytes == mp4.stat().st_size

    # Damaged HONOR envelopes must fail verification.
    for bad in (
        combo[:-1],
        combo[:-20] + b"LIVE_99999999999999 ",
        combo[:gain_end] + b"X" + combo[gain_end:],
    ):
        assert not verify_bytes(bad, ultrahdr_app=tools["ultrahdr_app"]).valid
