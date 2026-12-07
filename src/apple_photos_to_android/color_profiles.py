"""Cross-platform Display P3 ICC v2 profile generator and resolver."""

from __future__ import annotations

import os
import struct
from functools import lru_cache
from pathlib import Path

# ICC PCS D50 illuminant fixed-point values per ICC specification.
_D50_XYZ = (0.96420288, 1.00000000, 0.82490540)

# Display P3 primaries chromatically adapted from D65 to D50 via Bradford.
_DISPLAY_P3_R_XYZ = (0.515121, 0.241196, -0.001053)
_DISPLAY_P3_G_XYZ = (0.291977, 0.692245, 0.041885)
_DISPLAY_P3_B_XYZ = (0.157104, 0.066574, 0.784073)

# Standard Bradford chromatic adaptation matrix (D65 -> D50).
_BRADFORD_D65_TO_D50 = (
    1.0478112,
    0.0228866,
    -0.0501270,
    0.0295424,
    0.9904844,
    -0.0170491,
    -0.0092345,
    0.0150436,
    0.7521316,
)


def _s15fixed16(value: float) -> bytes:
    scaled = round(value * 65536.0)
    return struct.pack(">i", scaled)


def _pad4(data: bytes) -> bytes:
    rem = len(data) % 4
    return data if rem == 0 else data + b"\x00" * (4 - rem)


def _xyz_tag(xyz: tuple[float, float, float]) -> bytes:
    return b"XYZ \x00\x00\x00\x00" + b"".join(_s15fixed16(v) for v in xyz)


def _sf32_tag(values: tuple[float, ...]) -> bytes:
    return b"sf32\x00\x00\x00\x00" + b"".join(_s15fixed16(v) for v in values)


def _text_tag(text: str) -> bytes:
    encoded = text.encode("ascii") + b"\x00"
    return b"text\x00\x00\x00\x00" + encoded


def _desc_tag(text: str) -> bytes:
    encoded = text.encode("ascii") + b"\x00"
    header = struct.pack(">4sII", b"desc", 0, len(encoded))
    # Unicode language/count (8 bytes) + ScriptCode code/count (3 bytes) + 67-byte buffer.
    trailer = struct.pack(">IIHB", 0, 0, 0, 0) + b"\x00" * 67
    return header + encoded + trailer


def _srgb_curv_tag(entries: int = 1024) -> bytes:
    points: list[int] = []
    for idx in range(entries):
        x = idx / (entries - 1)
        y = x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4
        val = max(0, min(65535, round(y * 65535.0)))
        points.append(val)
    return struct.pack(f">4sII{entries}H", b"curv", 0, entries, *points)


@lru_cache(maxsize=1)
def build_display_p3_icc() -> bytes:
    """Build a self-contained, public-domain ICC v2.4.0 Display P3 RGB profile."""
    desc_bytes = _desc_tag("Display P3")
    cprt_bytes = _text_tag("CC0 Public Domain Display P3 ICC")
    wtpt_bytes = _xyz_tag(_D50_XYZ)
    chad_bytes = _sf32_tag(_BRADFORD_D65_TO_D50)
    r_xyz_bytes = _xyz_tag(_DISPLAY_P3_R_XYZ)
    g_xyz_bytes = _xyz_tag(_DISPLAY_P3_G_XYZ)
    b_xyz_bytes = _xyz_tag(_DISPLAY_P3_B_XYZ)
    trc_bytes = _srgb_curv_tag(1024)

    unique_payloads: list[tuple[str, bytes]] = [
        ("desc", desc_bytes),
        ("cprt", cprt_bytes),
        ("wtpt", wtpt_bytes),
        ("chad", chad_bytes),
        ("rXYZ", r_xyz_bytes),
        ("gXYZ", g_xyz_bytes),
        ("bXYZ", b_xyz_bytes),
        ("trc", trc_bytes),
    ]

    tag_specs: list[tuple[bytes, str]] = [
        (b"desc", "desc"),
        (b"cprt", "cprt"),
        (b"wtpt", "wtpt"),
        (b"chad", "chad"),
        (b"rXYZ", "rXYZ"),
        (b"gXYZ", "gXYZ"),
        (b"bXYZ", "bXYZ"),
        (b"rTRC", "trc"),
        (b"gTRC", "trc"),
        (b"bTRC", "trc"),
    ]

    table_size = 4 + 12 * len(tag_specs)
    cursor = 128 + table_size
    offsets: dict[str, tuple[int, int]] = {}
    body = bytearray()
    for key, payload in unique_payloads:
        offsets[key] = (cursor, len(payload))
        padded = _pad4(payload)
        body.extend(padded)
        cursor += len(padded)

    total_size = cursor
    header = struct.pack(
        ">I4sI4s4s4s6H4s4sI4s4sQI3i4s16s28s",
        total_size,
        b"\x00\x00\x00\x00",  # CMM type
        0x02400000,  # ICC v2.4.0
        b"mntr",  # Display device class
        b"RGB ",  # Data color space
        b"XYZ ",  # PCS
        2026,
        1,
        1,
        0,
        0,
        0,
        b"acsp",  # File signature
        b"\x00\x00\x00\x00",  # Primary platform
        0,  # Flags
        b"\x00\x00\x00\x00",  # Device manufacturer
        b"\x00\x00\x00\x00",  # Device model
        0,  # Device attributes
        0,  # Rendering intent: Perceptual
        *(round(v * 65536.0) for v in _D50_XYZ),
        b"\x00\x00\x00\x00",  # Profile creator
        b"\x00" * 16,  # Profile ID
        b"\x00" * 28,  # Reserved
    )
    if len(header) != 128:
        raise AssertionError(f"ICC header length must be 128, got {len(header)}")

    tag_table = bytearray(struct.pack(">I", len(tag_specs)))
    for sig, key in tag_specs:
        off, size = offsets[key]
        tag_table.extend(struct.pack(">4sII", sig, off, size))

    return header + bytes(tag_table) + bytes(body)


def resolve_display_p3_icc(override_path: Path | None = None) -> tuple[bytes, str]:
    """Resolve Display P3 ICC bytes from explicit path, env override, or built-in profile."""
    candidate = override_path
    source_kind = "explicit Display P3 ICC"
    if candidate is None:
        env_value = os.environ.get("DISPLAY_P3_ICC")
        if env_value:
            candidate = Path(env_value)
            source_kind = "DISPLAY_P3_ICC override"
    if candidate is not None:
        resolved = candidate.expanduser()
        if not resolved.is_file():
            raise FileNotFoundError(f"Display P3 ICC file not found: {resolved}")
        return resolved.read_bytes(), f"{source_kind} ({resolved})"
    return build_display_p3_icc(), "built-in Display P3 ICC (CC0)"
