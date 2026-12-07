"""Tests for built-in CC0 Display P3 ICC profile generation and resolution."""

from __future__ import annotations

import io
import struct
from pathlib import Path

import pytest
from PIL import Image, ImageCms

from apple_photos_to_android.color_profiles import (
    build_display_p3_icc,
    resolve_display_p3_icc,
)


def test_builtin_display_p3_icc_structure_and_d50_sum() -> None:
    icc = build_display_p3_icc()
    assert len(icc) == struct.unpack_from(">I", icc, 0)[0]
    assert icc[36:40] == b"acsp"
    assert icc[16:20] == b"RGB "
    assert icc[20:24] == b"XYZ "

    tag_count = struct.unpack_from(">I", icc, 128)[0]
    tags: dict[bytes, tuple[int, int]] = {}
    for idx in range(tag_count):
        sig, offset, size = struct.unpack_from(">4sII", icc, 132 + idx * 12)
        tags[sig] = (offset, size)
    assert {
        b"desc",
        b"cprt",
        b"wtpt",
        b"chad",
        b"rXYZ",
        b"gXYZ",
        b"bXYZ",
        b"rTRC",
        b"gTRC",
        b"bTRC",
    } <= set(tags)

    def read_xyz(sig: bytes) -> tuple[float, float, float]:
        off, _ = tags[sig]
        return tuple(v / 65536.0 for v in struct.unpack_from(">3i", icc, off + 8))  # type: ignore[return-value]

    r = read_xyz(b"rXYZ")
    g = read_xyz(b"gXYZ")
    b = read_xyz(b"bXYZ")
    wtpt = read_xyz(b"wtpt")
    assert sum(x for x, _, _ in (r, g, b)) == pytest.approx(wtpt[0], abs=1e-4)
    assert sum(y for _, y, _ in (r, g, b)) == pytest.approx(wtpt[1], abs=1e-4)
    assert sum(z for _, _, z in (r, g, b)) == pytest.approx(wtpt[2], abs=1e-4)


def test_builtin_display_p3_icc_imagecms_transform() -> None:
    icc = build_display_p3_icc()
    prof = ImageCms.getOpenProfile(io.BytesIO(icc))
    assert ImageCms.getProfileName(prof).strip() == "Display P3"
    srgb = ImageCms.createProfile("sRGB")
    xform = ImageCms.buildTransformFromOpenProfiles(prof, srgb, "RGB", "RGB")
    sample = Image.new("RGB", (8, 8), (180, 90, 70))
    converted = ImageCms.applyTransform(sample, xform)
    # P3 primaries differ from sRGB; mid-tone chromatic color shifts under adaptation.
    assert converted.getpixel((0, 0)) != (180, 90, 70)


def test_resolve_display_p3_icc_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    builtin_bytes, desc = resolve_display_p3_icc()
    assert "built-in" in desc

    env_icc = tmp_path / "env.icc"
    env_icc.write_bytes(b"env-icc")
    monkeypatch.setenv("DISPLAY_P3_ICC", str(env_icc))
    data, env_desc = resolve_display_p3_icc()
    assert data == b"env-icc"
    assert "DISPLAY_P3_ICC" in env_desc

    explicit_icc = tmp_path / "explicit.icc"
    explicit_icc.write_bytes(b"explicit-icc")
    data2, exp_desc = resolve_display_p3_icc(explicit_icc)
    assert data2 == b"explicit-icc"
    assert "explicit" in exp_desc

    with pytest.raises(FileNotFoundError):
        resolve_display_p3_icc(tmp_path / "missing.icc")
    assert builtin_bytes == build_display_p3_icc()
