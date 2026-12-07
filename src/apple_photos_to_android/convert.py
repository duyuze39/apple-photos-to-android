"""Convert Apple HDR HEIC/HEIF photos (and optional Live Photo video) into Ultra HDR JPEGs."""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import tempfile
from datetime import datetime
from pathlib import Path
from typing import Any

from .color_profiles import resolve_display_p3_icc
from .jpeg_container import FormatError, validate_motion_video
from .profiles import NamingStyle, get_profile
from .verify import verify_file
from .workflow import check_pair, resolve_executable

APPLE_AUX_TYPE = "urn:com:apple:photo:2020:aux:hdrgainmap"


class ConversionError(RuntimeError):
    """Raised when single-file HDR conversion or validation fails."""

    def __init__(self, message: str, code: str = "CONVERSION_FAILED") -> None:
        self.code = code
        super().__init__(message)


def _require_python_deps() -> tuple[Any, Any, Any, Any]:
    try:
        import numpy as np
        import pillow_heif
        from PIL import Image, ImageOps
    except ImportError as exc:
        raise ConversionError(
            "missing Python dependency; install numpy, Pillow, and pillow-heif on Python 3.10+",
            code="DEPENDENCY_MISSING",
        ) from exc
    return np, Image, ImageOps, pillow_heif


def _tool_output(cmd: list[str], timeout: int = 60) -> str:
    result = subprocess.run(
        cmd,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        timeout=timeout,
    )
    if result.returncode != 0:
        detail = result.stdout.strip()[-2000:]
        raise ConversionError(f"command failed ({result.returncode}): {' '.join(cmd)}\n{detail}")
    return result.stdout


def _check_ultrahdr_version(binary: str) -> None:
    result = subprocess.run(
        [binary], stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, timeout=30
    )
    match = re.search(r"lib version:\s*v?(\d+)\.(\d+)\.(\d+)", result.stdout)
    if not match:
        raise ConversionError("could not determine ultrahdr_app version", code="DEPENDENCY_VERSION")
    version = tuple(map(int, match.groups()))
    if version < (2, 0, 0):
        raise ConversionError(
            f"ultrahdr_app {version} is too old; version 2.0.0 or newer is required",
            code="DEPENDENCY_VERSION",
        )


def read_live_photo_presentation_timestamp(path: Path, exiftool: str) -> int:
    """Return the Apple still-image metadata sample time in microseconds."""
    output = _tool_output(
        [
            exiftool,
            "-j",
            "-n",
            "-G1",
            "-s",
            "-a",
            "-ee3",
            "-StillImageTime",
            "-MediaDuration",
            "-TrackDuration",
            str(path),
        ]
    )
    try:
        record = json.loads(output)[0]
    except (json.JSONDecodeError, IndexError, TypeError) as exc:
        raise ConversionError("ExifTool did not return valid Live Photo timing JSON") from exc
    tracks = [key.split(":", 1)[0] for key in record if key.endswith(":StillImageTime")]
    if len(tracks) != 1:
        raise ConversionError(
            f"expected exactly one Apple StillImageTime track, found {len(tracks)}"
        )
    track = tracks[0]
    try:
        track_duration = float(record[f"{track}:TrackDuration"])
        sample_duration = float(record[f"{track}:MediaDuration"])
    except (KeyError, TypeError, ValueError) as exc:
        raise ConversionError("Apple StillImageTime track has incomplete timing metadata") from exc
    timestamp_us = round((track_duration - sample_duration) * 1_000_000)
    if timestamp_us < 0:
        if timestamp_us >= -1_000:
            return 0
        raise ConversionError(
            f"computed negative Live Photo presentation timestamp: {timestamp_us}"
        )
    return timestamp_us


def _suffix_value(record: dict[str, object], *suffixes: str) -> object | None:
    for suffix in suffixes:
        for key, val in record.items():
            if key.lower().endswith(suffix.lower()):
                return val
    return None


def read_apple_metadata(
    path: Path, exiftool: str, headroom_override: float | None = None
) -> dict[str, object]:
    """Read Apple HDR headroom metadata and validate Display P3 color tagging."""
    output = _tool_output(
        [
            exiftool,
            "-j",
            "-n",
            "-G1",
            "-s",
            "-XMP:HDRGainMapVersion",
            "-XMP:HDRGainMapHeadroom",
            "-Apple:HDRHeadroom",
            "-Apple:HDRGain",
            "-MakerNotes:HDRHeadroom",
            "-MakerNotes:HDRGain",
            "-ICC_Profile:ProfileDescription",
            "-EXIF:Orientation",
            str(path),
        ]
    )
    try:
        record = json.loads(output)[0]
    except (json.JSONDecodeError, IndexError, TypeError) as exc:
        raise ConversionError("ExifTool did not return valid metadata JSON") from exc

    version = _suffix_value(record, ":HDRGainMapVersion")
    if version is None:
        raise ConversionError("input has no Apple HDRGainMapVersion metadata")
    direct_headroom = _suffix_value(record, ":HDRGainMapHeadroom")
    if headroom_override is not None:
        headroom = float(headroom_override)
        source = "same-asset original metadata override"
    elif direct_headroom is not None:
        headroom = float(direct_headroom)  # type: ignore[arg-type]
        source = "XMP HDRGainMapHeadroom"
    else:
        maker33 = _suffix_value(record, ":HDRHeadroom")
        maker48 = _suffix_value(record, ":HDRGain")
        if maker33 is None or maker48 is None:
            raise ConversionError("input is missing Apple HDR headroom MakerNote values 33/48")
        maker33_f = float(maker33)  # type: ignore[arg-type]
        maker48_f = float(maker48)  # type: ignore[arg-type]
        if maker33_f < 1.0:
            stops = -20.0 * maker48_f + 1.8 if maker48_f <= 0.01 else -0.101 * maker48_f + 1.601
        else:
            stops = -70.0 * maker48_f + 3.0 if maker48_f <= 0.01 else -0.303 * maker48_f + 2.303
        headroom = 2.0 ** max(stops, 0.0)
        source = "Apple MakerNote 33/48"
    if not math.isfinite(headroom) or not 1.0 < headroom <= 64.0:
        raise ConversionError(f"computed Apple headroom is outside the supported range: {headroom}")

    profiles = [
        str(val) for key, val in record.items() if key.lower().endswith(":profiledescription")
    ]
    profile = next(
        (val for val in profiles if val.strip().lower() == "display p3"),
        next((val for val in profiles if "display p3" in val.lower()), None),
    )
    if profiles and profile is None:
        raise ConversionError(
            f"unsupported color profiles: {profiles!r}; expected a Display P3 primary"
        )
    return {
        "headroom": headroom,
        "headroom_source": source,
        "profile": profile,
        "profiles": profiles,
        "raw": record,
    }


def rec709_eotf(values: Any, np: Any) -> Any:
    """Inverse Rec.709 OETF, as required by Apple's gain-map documentation."""
    return np.where(values < 0.081, values / 4.5, ((values + 0.099) / 1.099) ** (1.0 / 0.45))


def prepare_still(
    input_path: Path,
    work_dir: Path,
    *,
    headroom: float,
    base_quality: int,
    gain_quality: int,
    display_p3_icc: Path | None = None,
) -> tuple[Path, Path, Path, dict[str, object]]:
    """Decode Apple HEIC primary + gain-map auxiliary image and write Ultra HDR inputs."""
    np, Image, ImageOps, pillow_heif = _require_python_deps()
    try:
        heif = pillow_heif.open_heif(input_path, convert_hdr_to_8bit=True)
    except Exception as exc:
        raise ConversionError(f"pillow-heif could not open input: {exc}") from exc

    aux = heif.info.get("aux") or {}
    ids = aux.get(APPLE_AUX_TYPE) or []
    if len(ids) != 1:
        raise ConversionError(
            f"expected exactly one Apple HDR gain-map auxiliary image, found {len(ids)}"
        )
    try:
        primary_source = heif.to_pillow()
        oriented_primary = ImageOps.exif_transpose(primary_source)
        primary = oriented_primary.convert("RGB")
        gain_pillow = heif.get_aux_image(ids[0]).to_pillow().convert("L")
    except Exception as exc:
        raise ConversionError(f"could not decode HEIC primary/gain-map images: {exc}") from exc

    pw, ph = primary.size
    gw, gh = gain_pillow.size
    if pw <= 0 or ph <= 0 or gw <= 0 or gh <= 0:
        raise ConversionError("decoded image has invalid dimensions")
    if abs((pw / ph) - (gw / gh)) > 0.01:
        raise ConversionError(f"primary and gain-map aspect ratios differ: {pw}x{ph} vs {gw}x{gh}")

    gm = np.asarray(gain_pillow, dtype=np.float32) / np.float32(255.0)
    gm_linear = rec709_eotf(gm, np)
    pixel_gain = 1.0 + (np.float32(headroom) - 1.0) * gm_linear
    recovery = np.log2(pixel_gain) / np.float32(math.log2(headroom))
    recovery = np.clip(recovery, 0.0, 1.0)
    encoded = np.floor(recovery * 255.0 + 0.5).astype(np.uint8)
    gain_image = Image.fromarray(encoded)

    base_path = work_dir / "base.jpg"
    gain_path = work_dir / "gain.jpg"
    metadata_path = work_dir / "gainmap.cfg"
    save_args: dict[str, object] = {"quality": base_quality, "subsampling": "4:2:0"}

    icc = primary_source.info.get("icc_profile")
    icc_source = "embedded primary ICC"
    if not icc:
        nclx = primary_source.info.get("nclx_profile") or {}
        if int(nclx.get("color_primaries", -1)) != 12 or int(
            nclx.get("transfer_characteristics", -1)
        ) not in {1, 13}:
            raise ConversionError(
                "input HEIC has neither a primary ICC profile nor a Display P3 NCLX profile"
            )
        try:
            icc, icc_source = resolve_display_p3_icc(display_p3_icc)
        except OSError as exc:
            raise ConversionError(str(exc)) from exc
    save_args["icc_profile"] = icc

    parsed_exif = oriented_primary.getexif()
    exif = parsed_exif.tobytes() if len(parsed_exif) else None
    if exif:
        save_args["exif"] = exif

    primary.save(base_path, "JPEG", **save_args)
    gain_image.save(gain_path, "JPEG", quality=gain_quality, subsampling=0)
    metadata_path.write_text(
        "\n".join(
            [
                f"--maxContentBoost {headroom:.9g}",
                "--minContentBoost 1.0",
                "--gamma 1.0",
                "--offsetSdr 0.0",
                "--offsetHdr 0.0",
                "--hdrCapacityMin 1.0",
                f"--hdrCapacityMax {headroom:.9g}",
                "--useBaseColorSpace 1",
                "",
            ]
        ),
        encoding="utf-8",
    )
    return (
        base_path,
        gain_path,
        metadata_path,
        {
            "primary_size": [pw, ph],
            "gainmap_size": [gw, gh],
            "icc_bytes": len(icc),
            "icc_source": icc_source,
            "has_exif": bool(exif),
        },
    )


def encode_ultrahdr(
    base: Path, gain: Path, metadata_cfg: Path, output: Path, ultrahdr_app: str
) -> None:
    """Invoke libultrahdr reference encoder to produce a static Ultra HDR JPEG."""
    _tool_output(
        [
            ultrahdr_app,
            "-m",
            "0",
            "-i",
            str(base),
            "-g",
            str(gain),
            "-f",
            str(metadata_cfg),
            "-z",
            str(output),
        ],
        timeout=180,
    )
    if not output.is_file() or output.stat().st_size == 0:
        raise ConversionError("ultrahdr_app reported success but produced no output")


def prepare_video(
    input_path: Path,
    work_dir: Path,
    mode: str,
    ffmpeg: str | None,
) -> tuple[Path, str]:
    """Copy or normalize paired Live Photo video to MP4 with AAC audio."""
    if mode == "copy":
        mime = "video/quicktime" if input_path.suffix.lower() == ".mov" else "video/mp4"
        try:
            validate_motion_video(input_path.read_bytes(), mime)
        except FormatError as exc:
            raise ConversionError(f"video copy input is invalid: {exc}") from exc
        return input_path, mime
    try:
        binary = resolve_executable("ffmpeg", "FFMPEG", ffmpeg)
    except Exception as exc:
        raise ConversionError(str(exc), code="DEPENDENCY_MISSING") from exc
    output = work_dir / "motion.mp4"
    _tool_output(
        [
            binary,
            "-nostdin",
            "-y",
            "-i",
            str(input_path),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-map_metadata",
            "0",
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-ac",
            "2",
            "-ar",
            "44100",
            "-b:a",
            "128k",
            "-movflags",
            "+faststart",
            str(output),
        ],
        timeout=300,
    )
    return output, "video/mp4"


def audit_capture_metadata(source: Path, output: Path, exiftool: str) -> list[str]:
    """Verify capture timestamps, exposure parameters, and GPS tags match the source."""
    tags = (
        "Make",
        "Model",
        "DateTimeOriginal",
        "CreateDate",
        "OffsetTimeOriginal",
        "OffsetTimeDigitized",
        "SubSecTimeOriginal",
        "SubSecTimeDigitized",
        "ExposureTime",
        "FNumber",
        "ISO",
        "FocalLength",
        "LensModel",
        "GPSLatitude",
        "GPSLongitude",
        "GPSLatitudeRef",
        "GPSLongitudeRef",
        "GPSAltitude",
        "GPSAltitudeRef",
        "GPSDateStamp",
        "GPSTimeStamp",
    )
    records = json.loads(
        _tool_output(
            [
                exiftool,
                "-j",
                "-n",
                "-q",
                *(f"-EXIF:{tag}" for tag in tags),
                str(source),
                str(output),
            ]
        )
    )
    if len(records) != 2:
        raise ConversionError("EXIF audit did not return two records")
    checked = []
    for tag in tags:
        if tag not in records[0]:
            continue
        expected, actual = records[0][tag], records[1].get(tag)
        equal = actual == expected
        if isinstance(expected, (float, int)) and isinstance(actual, (float, int)):
            equal = math.isclose(expected, actual, rel_tol=1e-7, abs_tol=1e-7)
        if not equal:
            raise ConversionError(f"EXIF preservation failed for {tag}")
        checked.append(tag)
    return checked


def convert_file(
    input_path: Path,
    output_path: Path,
    *,
    video_path: Path | None = None,
    video_mode: str = "normalize",
    compatibility: str = "standard",
    presentation_timestamp_us: int = -1,
    base_quality: int = 95,
    gain_quality: int = 95,
    headroom_override: float | None = None,
    auto_name: bool = False,
    naming_style: NamingStyle | None = None,
    overwrite: bool = False,
    exiftool: str | None = None,
    ultrahdr_app: str | None = None,
    ffmpeg: str | None = None,
    display_p3_icc: Path | None = None,
) -> dict[str, object]:
    """Convert one Apple HDR HEIC (and optional Live Photo MOV/MP4) to Ultra HDR JPEG."""
    profile = get_profile(compatibility)
    resolved_input = input_path.resolve()
    resolved_output = output_path.resolve()

    try:
        exiftool_bin = resolve_executable("exiftool", "EXIFTOOL", exiftool)
        ultrahdr_bin = resolve_executable("ultrahdr_app", "ULTRAHDR_APP", ultrahdr_app)
    except Exception as exc:
        raise ConversionError(str(exc), code="DEPENDENCY_MISSING") from exc
    _check_ultrahdr_version(ultrahdr_bin)

    if auto_name:
        record = json.loads(
            _tool_output([exiftool_bin, "-j", "-DateTimeOriginal", str(resolved_input)])
        )[0]
        capture = record.get("DateTimeOriginal", "")
        if not re.fullmatch(r"\d{4}:\d{2}:\d{2} \d{2}:\d{2}:\d{2}", str(capture)):
            raise ConversionError("automatic naming requires a valid local EXIF DateTimeOriginal")
        try:
            stamp = datetime.strptime(str(capture), "%Y:%m:%d %H:%M:%S").strftime("%Y%m%d%H%M%S")
        except ValueError as exc:
            raise ConversionError("invalid EXIF capture date for automatic naming") from exc
        resolved_output = resolved_output / (
            profile.format_basename("IMG", stamp, style=naming_style) + ".jpg"
        )

    if not resolved_input.is_file():
        raise ConversionError(f"input file does not exist: {resolved_input}")
    if resolved_input.suffix.lower() not in {".heic", ".heif"}:
        raise ConversionError("input must be .heic or .heif")
    if resolved_output.suffix.lower() not in {".jpg", ".jpeg"}:
        raise ConversionError("output must use .jpg or .jpeg")
    if resolved_input == resolved_output:
        raise ConversionError("input and output paths must differ")
    if resolved_output.exists() and not overwrite:
        raise ConversionError("output exists; pass --overwrite to replace it")
    resolved_output.parent.mkdir(parents=True, exist_ok=True)

    resolved_video = video_path.resolve() if video_path is not None else None
    if resolved_video is not None:
        if not resolved_video.is_file():
            raise ConversionError(f"video file does not exist: {resolved_video}")
        try:
            check_pair(resolved_input, resolved_video, exiftool_bin)
        except Exception as exc:
            raise ConversionError(f"{getattr(exc, 'code', 'PAIR_ERROR')}: {exc}") from exc

    meta = read_apple_metadata(resolved_input, exiftool_bin, headroom_override)
    headroom = float(meta["headroom"])  # type: ignore[arg-type]

    # Stage on the destination filesystem so publication can be atomic.
    with tempfile.TemporaryDirectory(
        prefix=".apple-hdr-uhdr-", dir=resolved_output.parent
    ) as temp_name:
        work_dir = Path(temp_name)
        base, gain, cfg, image_info = prepare_still(
            resolved_input,
            work_dir,
            headroom=headroom,
            base_quality=base_quality,
            gain_quality=gain_quality,
            display_p3_icc=display_p3_icc,
        )
        profile.prepare_base_jpeg(base, has_video=resolved_video is not None, exiftool=exiftool_bin)
        still = work_dir / "still.jpg"
        encode_ultrahdr(base, gain, cfg, still, ultrahdr_bin)
        staged = work_dir / "final.jpg"

        if resolved_video is not None:
            prepared_video, video_mime = prepare_video(resolved_video, work_dir, video_mode, ffmpeg)
            if profile.requires_still_timestamp and presentation_timestamp_us == -1:
                presentation_timestamp_us = read_live_photo_presentation_timestamp(
                    resolved_video, exiftool_bin
                )
            ffmpeg_bin = (
                resolve_executable("ffmpeg", "FFMPEG", ffmpeg)
                if (video_mode == "normalize" or profile.requires_mp4_video or ffmpeg is not None)
                else None
            )
            try:
                combined = profile.assemble_hdr_motion(
                    still.read_bytes(),
                    prepared_video,
                    video_mime,
                    presentation_timestamp_us,
                    ffmpeg_bin,
                )
            except (FormatError, ValueError) as exc:
                raise ConversionError(f"could not build Motion Photo container: {exc}") from exc
            staged.write_bytes(combined)
        else:
            try:
                staged.write_bytes(profile.assemble_hdr_still(still.read_bytes()))
            except (FormatError, ValueError) as exc:
                raise ConversionError(f"could not normalize Ultra HDR container: {exc}") from exc

        report = verify_file(staged, ultrahdr_bin)
        if not report.valid:
            raise ConversionError("final verification failed: " + "; ".join(report.errors))
        profile.verify_generated_output(staged, route="hdr", has_video=resolved_video is not None)
        audited_exif = audit_capture_metadata(resolved_input, staged, exiftool_bin)

        if overwrite:
            os.replace(staged, resolved_output)
        else:
            try:
                os.link(staged, resolved_output)
            except FileExistsError as exc:
                raise ConversionError(
                    "output appeared during conversion; refusing to overwrite it"
                ) from exc
            except OSError as exc:
                raise ConversionError(
                    f"could not publish verified output atomically: {exc}"
                ) from exc
            staged.unlink()

    stat = resolved_input.stat()
    os.utime(resolved_output, ns=(stat.st_atime_ns, stat.st_mtime_ns))
    return {
        "input": str(resolved_input),
        "output": str(resolved_output),
        "headroom": headroom,
        "exif_audited_fields": audited_exif,
        "headroom_source": meta["headroom_source"],
        "video": str(resolved_video) if resolved_video else None,
        "compatibility": profile.name,
        "profile_status": profile.status,
        "device_validation": (
            f"{profile.display_name} ({profile.status}); validate on target device before bulk use"
        ),
        "presentation_timestamp_us": presentation_timestamp_us if resolved_video else None,
        **image_info,
    }


def bounded_quality(value: str) -> int:
    """Validate JPEG quality arguments within [85, 100]."""
    number = int(value)
    if not 85 <= number <= 100:
        raise argparse.ArgumentTypeError("quality must be in 85..100")
    return number
