"""Explicit media format classification, rendering, and post-build verification."""

from __future__ import annotations

import shutil
import tempfile
from pathlib import Path
from typing import Any

from .color_profiles import resolve_display_p3_icc
from .convert import (
    APPLE_AUX_TYPE,
    audit_capture_metadata,
    convert_file,
    prepare_video,
    read_apple_metadata,
    read_live_photo_presentation_timestamp,
)
from .jpeg_container import scan_jpeg, segment_payload
from .profiles import get_profile
from .verify import verify_file
from .video_color import ffmpeg_color_args
from .workflow import (
    check_pair,
    command,
    digest,
    fail,
    local_file,
    metadata,
    value,
    verify_video,
    video_metadata,
)

COPY_IMAGES = {".jpg", ".jpeg", ".png", ".gif", ".webp"}


def classify(row: dict[str, Any], tools: dict[str, Any]) -> str:
    """Assign an explicit media route or fail with a structured blocker code."""
    p = local_file(row["path"])
    ext = p.suffix.lower()
    meta = metadata(p, tools["exiftool"])
    if row["kind"] == "video":
        codec = value(meta, "CompressorID")
        if codec not in ("hvc1", "hev1", "avc1", "dvh1", "dvhe"):
            fail("VIDEO_CODEC_UNSUPPORTED", str(codec))
        return "video_remux"

    if ext in (".heic", ".heif"):
        import pillow_heif

        heif = pillow_heif.open_heif(p, convert_hdr_to_8bit=True)
        aux = heif.info.get("aux") or {}
        apple = aux.get(APPLE_AUX_TYPE) or []
        if value(meta, "HDRGainMapVersion") is not None or apple:
            if len(apple) != 1 or value(meta, "HDRGainMapVersion") is None:
                fail("HDR_METADATA_INCOMPLETE", "Apple gain map and metadata must both exist")
            return "hdr"
        nclx = heif.info.get("nclx_profile") or {}
        if int(nclx.get("transfer_characteristics", 13)) in (16, 18):
            fail("HDR_FORMAT_UNSUPPORTED", "HDR HEIF without supported Apple gain map")
        if any("hdr" in str(k).lower() or "gain" in str(k).lower() for k in aux):
            fail("HDR_FORMAT_UNSUPPORTED", "unknown HDR auxiliary image")
        return "sdr_live" if row.get("video") else "sdr_render"

    if ext in COPY_IMAGES:
        if value(meta, "HDRGainMapVersion") is not None:
            fail("APPLE_HDR_JPEG_UNSUPPORTED", "Apple JPEG gain-map conversion is not implemented")
        if row.get("video"):
            if ext not in (".jpg", ".jpeg"):
                fail("LIVE_FORMAT_UNSUPPORTED", "SDR live still must be JPEG or HEIC")
            raw_bytes = p.read_bytes()
            span = scan_jpeg(raw_bytes)
            has_mpf = any(
                s.marker == 0xE2 and segment_payload(raw_bytes, s).startswith(b"MPF\0")
                for s in span.segments
            )
            if span.end != len(raw_bytes) or has_mpf:
                fail(
                    "JPEG_HDR_MOTION_COMBINE_UNSUPPORTED",
                    "existing multipicture/trailer must not be overwritten",
                )
            return "sdr_live"
        return "copy_image"

    if ext in (".tif", ".tiff"):
        return "sdr_render"

    fail("FORMAT_UNSUPPORTED", f"{ext}: RAW/unknown format needs an explicit tested renderer")


def decoded_image(path: str | Path) -> None:
    """Verify that an image decodes cleanly within bounded memory limits."""
    from PIL import Image

    with Image.open(path) as im:
        if im.format == "JPEG" and im.width * im.height > 70_000_000:
            im.draft("RGB", (2048, 2048))
        im.load()
        if im.width <= 0 or im.height <= 0:
            fail("IMAGE_DECODE_FAILED", "empty image")


def render_sdr(row: dict[str, Any], output: Path, tools: dict[str, Any]) -> None:
    """Render a color-managed SDR HEIC/HEIF/TIFF/JPEG to a verified baseline JPEG."""
    from PIL import Image, ImageCms, ImageOps

    p = Path(row["path"])
    if p.suffix.lower() in (".heic", ".heif"):
        import pillow_heif

        source = pillow_heif.open_heif(p, convert_hdr_to_8bit=True).to_pillow()
    else:
        source = Image.open(p)

    try:
        oriented = ImageOps.exif_transpose(source)
        icc = source.info.get("icc_profile")
        if not icc:
            nclx = source.info.get("nclx_profile") or {}
            primaries = nclx.get("color_primaries")
            transfer = nclx.get("transfer_characteristics")
            if primaries == 12 and transfer in (1, 13):
                icc, _ = resolve_display_p3_icc()
            elif (primaries == 1 and transfer == 13) or (
                source.getexif().get_ifd(0x8769).get(0xA001) == 1
            ):
                icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
            else:
                fail(
                    "COLOR_PROFILE_MISSING",
                    "untagged SDR input is not assigned an invented color space",
                )
        oriented.convert("RGB").save(
            output,
            "JPEG",
            quality=95,
            subsampling="4:2:0",
            icc_profile=icc,
            exif=oriented.getexif().tobytes(),
        )
    finally:
        source.close()
    audit_capture_metadata(p, output, tools["exiftool"])


def build_media(
    job: dict[str, Any],
    output: Path,
    tools: dict[str, Any],
    target: str,
) -> None:
    """Execute the routed conversion for one asset and verify the canonical output."""
    row = job["asset"]
    route = job["route"]
    source = Path(row["path"])
    profile = get_profile(target)

    if route == "hdr":
        headroom_override: float | None = None
        if row.get("edited"):
            try:
                read_apple_metadata(source, tools["exiftool"])
            except Exception:
                original = read_apple_metadata(Path(row["original"]), tools["exiftool"])
                headroom_override = float(original["headroom"])  # type: ignore[arg-type]
        convert_file(
            source,
            output,
            video_path=Path(row["video"]) if row.get("video") else None,
            compatibility=target,
            headroom_override=headroom_override,
            overwrite=True,
            exiftool=tools["exiftool"],
            ultrahdr_app=tools["ultrahdr_app"],
            ffmpeg=tools["ffmpeg"],
        )
    elif route == "copy_image":
        decoded_image(source)
        shutil.copyfile(source, output)
    elif route == "sdr_render":
        render_sdr(row, output, tools)
    elif route == "sdr_live":
        video_src = Path(row["video"])
        check_pair(source, video_src, tools["exiftool"])
        with tempfile.TemporaryDirectory(dir=output.parent) as temp:
            temp_dir = Path(temp)
            base = temp_dir / "base.jpg"
            render_sdr(row, base, tools)
            profile.prepare_base_jpeg(base, has_video=True, exiftool=tools["exiftool"])
            video, mime = prepare_video(video_src, temp_dir, "normalize", tools["ffmpeg"])
            timestamp = read_live_photo_presentation_timestamp(video_src, tools["exiftool"])
            blob = profile.assemble_sdr_motion(
                base.read_bytes(), video, mime, timestamp, tools["ffmpeg"]
            )
            output.write_bytes(blob)
    elif route == "video_remux":
        m = video_metadata(source, tools["exiftool"], tools["ffmpeg"])
        colors = ffmpeg_color_args(
            m["ColorPrimaries"], m["TransferCharacteristics"], m["MatrixCoefficients"]
        )
        args: list[str | Path] = [
            tools["ffmpeg"],
            "-nostdin",
            "-y",
            "-v",
            "error",
            "-i",
            source,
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
            *colors,
        ]
        if m["VideoFullRangeFlag"] is not None:
            args += ["-color_range", "pc" if m["VideoFullRangeFlag"] else "tv"]
        command([*args, "-movflags", "+faststart+write_colr", output], timeout=600)
    else:
        fail("FORMAT_UNSUPPORTED", str(route))

    verify_media(job, output, tools, target)


def verify_media(
    job: dict[str, Any],
    path: Path,
    tools: dict[str, Any],
    target: str,
) -> None:
    """Validate structure, pixel decodability, EXIF, and embedded/standalone video fidelity."""
    route = job["route"]
    row = job["asset"]
    profile = get_profile(target)

    if route == "hdr":
        report = verify_file(path, tools["ultrahdr_app"])
        if not report.valid:
            fail("HDR_VERIFICATION_FAILED", "; ".join(report.errors))
    elif route != "video_remux":
        decoded_image(path)

    if route == "copy_image" and digest(path) != digest(row["path"]):
        fail("COPY_CHANGED", "copied image is not byte-identical")

    if route in ("hdr", "sdr_render", "sdr_live"):
        audit_capture_metadata(Path(row["path"]), path, tools["exiftool"])

    profile.verify_generated_output(path, route=route, has_video=bool(row.get("video")))

    if route == "video_remux":
        verify_video(row["path"], path, tools)
    elif row.get("video"):
        with tempfile.TemporaryDirectory() as temp:
            video = Path(temp) / "motion.mp4"
            video.write_bytes(
                profile.extract_motion_video(path.read_bytes(), is_hdr=(route == "hdr"))
            )
            verify_video(row["video"], video, tools)
