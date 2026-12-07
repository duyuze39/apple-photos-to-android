"""Strict structural verifier for Ultra HDR and Motion Photo JPEGs."""

from __future__ import annotations

import json
import shutil
import subprocess
import tempfile
from dataclasses import asdict, dataclass
from io import BytesIO
from pathlib import Path

from .jpeg_container import (
    NS_HDRGM,
    FormatError,
    find_mpf_segment,
    find_xmp_segment,
    parse_container_items,
    parse_mpf,
    scan_jpeg,
    segment_payload,
    validate_motion_video,
    xmp_xml,
)
from .profiles import list_profiles


@dataclass
class VerificationReport:
    """Structured structural and reference-probe validation summary."""

    path: str
    valid: bool
    primary_bytes: int = 0
    gainmap_bytes: int = 0
    video_bytes: int = 0
    semantics: tuple[str, ...] = ()
    has_icc: bool = False
    has_exif: bool = False
    has_iso_21496_1: bool = False
    mpf_valid: bool = False
    primary_decodes: bool = False
    gainmap_decodes: bool = False
    reference_probe: bool | None = None
    errors: tuple[str, ...] = ()
    warnings: tuple[str, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """Serialize report for JSON output."""
        return asdict(self)


def _decode_jpeg(blob: bytes) -> bool:
    try:
        from PIL import Image

        with Image.open(BytesIO(blob)) as image:
            image.load()
        return True
    except Exception:
        return False


def verify_bytes(
    data: bytes,
    path: str = "<memory>",
    ultrahdr_app: str | None = None,
) -> VerificationReport:
    """Validate Ultra HDR container layout, GContainer, MPF, ICC, video, and libultrahdr probe."""
    errors: list[str] = []
    warnings: list[str] = []
    report = VerificationReport(path=path, valid=False)
    try:
        primary = scan_jpeg(data, 0)
        report.primary_bytes = primary.end
        report.primary_decodes = _decode_jpeg(data[: primary.end])
        if not report.primary_decodes:
            errors.append("primary JPEG does not decode")

        report.has_icc = any(
            seg.marker == 0xE2 and segment_payload(data, seg).startswith(b"ICC_PROFILE\x00")
            for seg in primary.segments
        )
        report.has_exif = any(
            seg.marker == 0xE1 and segment_payload(data, seg).startswith(b"Exif\x00\x00")
            for seg in primary.segments
        )
        report.has_iso_21496_1 = any(
            seg.marker == 0xE2
            and segment_payload(data, seg).startswith(b"urn:iso:std:iso:ts:21496:-1\x00")
            for seg in primary.segments
        )
        if not report.has_icc:
            errors.append("primary JPEG has no ICC profile")
        if not report.has_iso_21496_1:
            warnings.append("ISO 21496-1 metadata is absent; legacy Ultra HDR XMP may still work")

        xmp_seg = find_xmp_segment(data, primary, require_container=True)
        xml = xmp_xml(data, xmp_seg)
        items = parse_container_items(xml)
        semantics = tuple(item["semantic"] for item in items)
        report.semantics = semantics
        if semantics not in {("Primary", "GainMap"), ("Primary", "GainMap", "MotionPhoto")}:
            errors.append(f"invalid GContainer semantic order: {semantics}")
        if NS_HDRGM.encode() not in xml or b"hdrgm:Version" not in xml:
            errors.append("primary XMP does not signal hdrgm:Version")

        if len(items) < 2:
            raise FormatError("GContainer has no GainMap item")
        try:
            gain_len = int(items[1]["length"])
        except (TypeError, ValueError) as exc:
            raise FormatError("GainMap Item:Length is invalid") from exc
        if gain_len <= 0:
            raise FormatError("GainMap Item:Length must be positive")
        gain_start = primary.end
        gain = scan_jpeg(data, gain_start)
        actual_gain_len = gain.end - gain.start
        report.gainmap_bytes = actual_gain_len
        if actual_gain_len != gain_len:
            errors.append(f"GainMap length mismatch: XMP={gain_len}, actual={actual_gain_len}")
        report.gainmap_decodes = _decode_jpeg(data[gain.start : gain.end])
        if not report.gainmap_decodes:
            errors.append("gain-map JPEG does not decode")

        gain_xmps = [
            seg
            for seg in gain.segments
            if seg.marker == 0xE1
            and segment_payload(data, seg).startswith(b"http://ns.adobe.com/xap/1.0/\x00")
        ]
        has_gain_xmp = any(
            b"GainMapMax" in segment_payload(data, seg)
            and b"HDRCapacityMax" in segment_payload(data, seg)
            for seg in gain_xmps
        )
        has_gain_iso = any(
            seg.marker == 0xE2
            and segment_payload(data, seg).startswith(b"urn:iso:std:iso:ts:21496:-1\x00")
            for seg in gain.segments
        )
        if not has_gain_xmp and not has_gain_iso:
            errors.append("gain map has neither hdrgm metadata nor ISO 21496-1 metadata")

        mpf_seg = find_mpf_segment(data, primary)
        mpf = parse_mpf(data, mpf_seg)
        entries = mpf["entries"]
        if not isinstance(entries, list) or len(entries) != 2:
            count = len(entries) if isinstance(entries, list) else 0
            errors.append(f"MPF contains {count} images instead of 2")
        else:
            p, g = entries
            if p["size"] != primary.end or p["offset"] != 0:
                errors.append(
                    f"MPF primary entry mismatch: size={p['size']} "
                    f"offset={p['offset']} actual={primary.end}"
                )
            resolved_gain_start = int(mpf["tiff_start"]) + g["offset"]  # type: ignore[arg-type]
            if g["size"] != actual_gain_len or resolved_gain_start != gain.start:
                errors.append(
                    "MPF gain entry mismatch: "
                    f"size={g['size']} offset-resolves={resolved_gain_start}, "
                    f"actual-size={actual_gain_len} actual-start={gain.start}"
                )
        report.mpf_valid = not any(message.startswith("MPF") for message in errors)

        if semantics == ("Primary", "GainMap", "MotionPhoto"):
            try:
                video_len = int(items[2]["length"])
            except (TypeError, ValueError) as exc:
                raise FormatError("MotionPhoto Item:Length is invalid") from exc
            video = data[gain.end :]
            report.video_bytes = len(video)
            if len(video) != video_len:
                errors.append(f"MotionPhoto length mismatch: XMP={video_len}, actual={len(video)}")
            try:
                validate_motion_video(video, items[2]["mime"])
            except FormatError as exc:
                errors.append(str(exc))
        elif gain.end != len(data):
            claimed = None
            for profile in list_profiles():
                claimed = profile.verify_hdr_trailing(data, gain.end)
                if claimed is not None:
                    break
            if claimed is not None:
                video_bytes, trail_errors, trail_warnings = claimed
                report.video_bytes = video_bytes
                errors.extend(trail_errors)
                warnings.extend(trail_warnings)
            else:
                errors.append(f"unexpected {len(data) - gain.end} trailing bytes after gain map")

        probe_bin = ultrahdr_app or shutil.which("ultrahdr_app")
        if probe_bin:
            with tempfile.TemporaryDirectory(prefix="uhdr-probe-") as tmpdir:
                probe_path = Path(tmpdir) / "still.jpg"
                probe_path.write_bytes(data[: gain.end])
                probe = subprocess.run(
                    [probe_bin, "-m", "1", "-j", str(probe_path), "-P"],
                    stdout=subprocess.PIPE,
                    stderr=subprocess.STDOUT,
                    text=True,
                    timeout=60,
                )
            report.reference_probe = probe.returncode == 0
            if not report.reference_probe:
                errors.append("Google libultrahdr reference probe rejected the still-image portion")
        else:
            report.reference_probe = None
            warnings.append("ultrahdr_app not found; skipped reference-decoder probe")
    except (FormatError, OSError, ValueError, subprocess.SubprocessError) as exc:
        errors.append(str(exc))

    report.errors = tuple(errors)
    report.warnings = tuple(warnings)
    report.valid = not errors
    return report


def verify_file(path: Path, ultrahdr_app: str | None = None) -> VerificationReport:
    """Verify an Ultra HDR or Motion Photo file on disk."""
    return verify_bytes(path.read_bytes(), str(path), ultrahdr_app)


def format_report_text(report: VerificationReport) -> str:
    """Render human-readable verification output."""
    state = "VALID" if report.valid else "INVALID"
    lines = [
        f"{state}: {report.path}",
        (
            f"  primary={report.primary_bytes} gainmap={report.gainmap_bytes} "
            f"video={report.video_bytes} semantics={','.join(report.semantics)}"
        ),
        (
            f"  ICC={report.has_icc} EXIF={report.has_exif} ISO21496={report.has_iso_21496_1} "
            f"MPF={report.mpf_valid} reference_probe={report.reference_probe}"
        ),
    ]
    for warning in report.warnings:
        lines.append(f"  warning: {warning}")
    for error in report.errors:
        lines.append(f"  error: {error}")
    return "\n".join(lines)


def format_report_json(report: VerificationReport) -> str:
    """Serialize VerificationReport to formatted JSON."""
    return json.dumps(asdict(report), ensure_ascii=False, indent=2)
