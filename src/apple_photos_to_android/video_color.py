"""Map ISO/ExifTool video colour codes to explicit FFmpeg enum names."""

from __future__ import annotations

COLOR_NAMES: dict[str, dict[int, str]] = {
    "primaries": {
        1: "bt709",
        2: "unspecified",
        4: "bt470m",
        5: "bt470bg",
        6: "smpte170m",
        7: "smpte240m",
        8: "film",
        9: "bt2020",
        10: "smpte428",
        11: "smpte431",
        12: "smpte432",
        22: "jedec-p22",
    },
    "transfer": {
        1: "bt709",
        2: "unspecified",
        4: "gamma22",
        5: "gamma28",
        6: "smpte170m",
        7: "smpte240m",
        8: "linear",
        9: "log100",
        10: "log316",
        11: "iec61966-2-4",
        12: "bt1361e",
        13: "iec61966-2-1",
        14: "bt2020-10",
        15: "bt2020-12",
        16: "smpte2084",
        17: "smpte428",
        18: "arib-std-b67",
    },
    "matrix": {
        0: "rgb",
        1: "bt709",
        2: "unspecified",
        4: "fcc",
        5: "bt470bg",
        6: "smpte170m",
        7: "smpte240m",
        8: "ycgco",
        9: "bt2020nc",
        10: "bt2020c",
        11: "smpte2085",
        12: "chroma-derived-nc",
        13: "chroma-derived-c",
        14: "ictcp",
    },
}


def ffmpeg_color_name(kind: str, value: object) -> str:
    """Return an unambiguous FFmpeg name or reject an unknown ISO code."""
    try:
        return COLOR_NAMES[kind][int(value)]  # type: ignore[arg-type]
    except (KeyError, TypeError, ValueError) as exc:
        raise ValueError(f"unsupported {kind} colour code: {value!r}") from exc


def ffmpeg_color_args(
    primaries: object | None,
    transfer: object | None,
    matrix: object | None,
) -> list[str]:
    """Build explicit FFmpeg color flags from ISO/ExifTool numeric codes."""
    args: list[str] = []
    if primaries is not None:
        args += ["-color_primaries", ffmpeg_color_name("primaries", primaries)]
    if transfer is not None:
        args += ["-color_trc", ffmpeg_color_name("transfer", transfer)]
    if matrix is not None:
        args += ["-colorspace", ffmpeg_color_name("matrix", matrix)]
    return args
