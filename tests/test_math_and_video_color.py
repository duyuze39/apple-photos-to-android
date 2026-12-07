"""Tests for Apple Rec.709 gain-map math and FFmpeg video color code mapping."""

from __future__ import annotations

import math

import numpy as np
import pytest

from apple_photos_to_android.convert import rec709_eotf
from apple_photos_to_android.video_color import ffmpeg_color_args, ffmpeg_color_name


def test_apple_gainmap_to_ultrahdr_math_invertible_within_8bit() -> None:
    encoded_apple = np.arange(256, dtype=np.float64) / 255.0
    headroom = 6.902454
    apple_gain = 1.0 + (headroom - 1.0) * rec709_eotf(encoded_apple, np)
    recovery = np.log2(apple_gain) / math.log2(headroom)
    quantized = np.floor(np.clip(recovery, 0.0, 1.0) * 255.0 + 0.5) / 255.0
    reconstructed_gain = np.power(2.0, quantized * math.log2(headroom))
    error_stops = np.abs(np.log2(reconstructed_gain) - np.log2(apple_gain))
    limit = math.log2(headroom) / (2.0 * 255.0) + 1e-12
    assert float(error_stops.max()) <= limit


def test_video_color_explicit_mapping_and_rejection() -> None:
    assert ffmpeg_color_args(6, 18, 5) == [
        "-color_primaries",
        "smpte170m",
        "-color_trc",
        "arib-std-b67",
        "-colorspace",
        "bt470bg",
    ]
    assert ffmpeg_color_args(12, None, 1) == [
        "-color_primaries",
        "smpte432",
        "-colorspace",
        "bt709",
    ]
    assert ffmpeg_color_name("matrix", 6) == "smpte170m"
    with pytest.raises(ValueError, match="unsupported matrix colour code"):
        ffmpeg_color_name("matrix", 255)
