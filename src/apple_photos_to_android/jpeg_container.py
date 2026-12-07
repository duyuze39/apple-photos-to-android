"""JPEG, Ultra HDR, GContainer XMP, and MPF container primitives.

This module deliberately does not decode image pixels. It parses JPEG marker
boundaries, GContainer XMP, and MPF offsets so container edits can be made
without scanning entropy-coded data for byte patterns.
"""

from __future__ import annotations

import io
import struct
import xml.etree.ElementTree as ET
from collections.abc import Iterable
from dataclasses import dataclass

XMP_HEADER = b"http://ns.adobe.com/xap/1.0/\x00"
NS_X = "adobe:ns:meta/"
NS_RDF = "http://www.w3.org/1999/02/22-rdf-syntax-ns#"
NS_CONTAINER = "http://ns.google.com/photos/1.0/container/"
NS_ITEM = "http://ns.google.com/photos/1.0/container/item/"
NS_HDRGM = "http://ns.adobe.com/hdr-gain-map/1.0/"
NS_CAMERA = "http://ns.google.com/photos/1.0/camera/"
NS_OP_CAMERA = "http://ns.oplus.com/photos/1.0/camera/"


class FormatError(ValueError):
    """Raised when input is truncated, ambiguous, or violates an invariant."""


def isobmff_box_types(data: bytes) -> tuple[bytes, ...]:
    """Return validated top-level ISO BMFF/QuickTime box types."""
    pos = 0
    types: list[bytes] = []
    while pos < len(data):
        if len(data) - pos < 8:
            raise FormatError("truncated ISO base media box header")
        size = struct.unpack_from(">I", data, pos)[0]
        box_type = data[pos + 4 : pos + 8]
        header = 8
        if size == 1:
            if len(data) - pos < 16:
                raise FormatError("truncated 64-bit ISO base media box header")
            size = struct.unpack_from(">Q", data, pos + 8)[0]
            header = 16
        elif size == 0:
            size = len(data) - pos
        if size < header or pos + size > len(data):
            raise FormatError(f"invalid {box_type!r} box size at video offset {pos}")
        if not all(0x20 <= byte <= 0x7E for byte in box_type):
            raise FormatError(f"invalid ISO base media box type at video offset {pos}")
        types.append(box_type)
        pos += size
    if pos != len(data) or not types:
        raise FormatError("invalid or empty ISO base media container")
    return tuple(types)


def validate_motion_video(data: bytes, mime: str) -> tuple[bytes, ...]:
    """Validate that embedded Motion Photo video has valid top-level ISO BMFF boxes."""
    types = isobmff_box_types(data)
    if b"moov" not in types or b"mdat" not in types:
        raise FormatError("Motion Photo video must contain top-level moov and mdat boxes")
    if mime == "video/mp4" and b"ftyp" not in types:
        raise FormatError("video/mp4 Motion Photo is missing a top-level ftyp box")
    if mime not in {"video/mp4", "video/quicktime"}:
        raise FormatError(f"unsupported Motion Photo MIME type: {mime}")
    return types


@dataclass(frozen=True)
class Segment:
    marker: int
    start: int
    end: int
    payload_start: int
    payload_end: int


@dataclass(frozen=True)
class JpegSpan:
    start: int
    end: int
    segments: tuple[Segment, ...]


def scan_jpeg(data: bytes, start: int = 0) -> JpegSpan:
    """Parse one JPEG and return its exact byte span.

    Entropy data is byte-stuffing aware and supports restart markers and
    progressive JPEGs with more than one scan.
    """
    if start < 0 or start + 2 > len(data) or data[start : start + 2] != b"\xff\xd8":
        raise FormatError(f"JPEG SOI not found at offset {start}")

    pos = start + 2
    in_entropy = False
    segments: list[Segment] = []

    while pos < len(data):
        if in_entropy:
            # Search entropy payloads in native C via bytes.find to avoid
            # slow Python byte loops while preserving byte-stuffing semantics.
            marker_start = data.find(b"\xff", pos)
            if marker_start < 0:
                break
            pos = marker_start
            while pos < len(data) and data[pos] == 0xFF:
                pos += 1
            if pos >= len(data):
                break
            marker = data[pos]
            pos += 1
            if marker == 0x00 or 0xD0 <= marker <= 0xD7:
                continue
            if marker == 0xD9:
                return JpegSpan(start, pos, tuple(segments))
            in_entropy = False
            pos = marker_start
            continue

        if data[pos] != 0xFF:
            raise FormatError(f"expected JPEG marker at offset {pos}")
        marker_start = pos
        while pos < len(data) and data[pos] == 0xFF:
            pos += 1
        if pos >= len(data):
            break
        marker = data[pos]
        pos += 1

        if marker == 0xD9:
            return JpegSpan(start, pos, tuple(segments))
        if marker == 0xD8 or marker == 0x01 or 0xD0 <= marker <= 0xD7:
            continue
        if pos + 2 > len(data):
            raise FormatError(f"truncated JPEG segment length at offset {marker_start}")
        length = struct.unpack_from(">H", data, pos)[0]
        if length < 2:
            raise FormatError(f"invalid JPEG segment length {length} at offset {marker_start}")
        payload_start = pos + 2
        segment_end = pos + length
        if segment_end > len(data):
            raise FormatError(f"JPEG segment at offset {marker_start} exceeds file size")
        segments.append(Segment(marker, marker_start, segment_end, payload_start, segment_end))
        pos = segment_end
        if marker == 0xDA:
            in_entropy = True

    raise FormatError(f"JPEG beginning at offset {start} has no EOI")


def segment_payload(data: bytes, segment: Segment) -> bytes:
    """Return the payload slice of a parsed JPEG segment."""
    return data[segment.payload_start : segment.payload_end]


def find_xmp_segment(data: bytes, jpeg: JpegSpan, require_container: bool = False) -> Segment:
    """Locate the unique XMP APP1 segment (optionally requiring GContainer)."""
    found: list[Segment] = []
    for seg in jpeg.segments:
        payload = segment_payload(data, seg)
        if (
            seg.marker == 0xE1
            and payload.startswith(XMP_HEADER)
            and (not require_container or b"Container:Directory" in payload)
        ):
            found.append(seg)
    if len(found) != 1:
        qualifier = " GContainer" if require_container else ""
        raise FormatError(f"expected exactly one{qualifier} XMP segment, found {len(found)}")
    return found[0]


def find_mpf_segment(data: bytes, jpeg: JpegSpan) -> Segment:
    """Locate the unique MPF APP2 segment."""
    found = [
        seg
        for seg in jpeg.segments
        if seg.marker == 0xE2 and segment_payload(data, seg).startswith(b"MPF\x00")
    ]
    if len(found) != 1:
        raise FormatError(f"expected exactly one MPF segment, found {len(found)}")
    return found[0]


def xmp_xml(data: bytes, segment: Segment) -> bytes:
    """Extract raw XMP XML bytes from an APP1 segment."""
    payload = segment_payload(data, segment)
    if not payload.startswith(XMP_HEADER):
        raise FormatError("APP1 segment is not standard XMP")
    return payload[len(XMP_HEADER) :]


def parse_container_items(xml: bytes) -> list[dict[str, str]]:
    """Parse Container:Directory items from an XMP XML payload."""
    try:
        root = ET.fromstring(xml)
    except ET.ParseError as exc:
        raise FormatError(f"invalid primary XMP XML: {exc}") from exc
    directory = root.find(f".//{{{NS_CONTAINER}}}Directory")
    if directory is None:
        raise FormatError("primary XMP has no Container:Directory")
    seq = directory.find(f"{{{NS_RDF}}}Seq")
    if seq is None:
        raise FormatError("Container:Directory has no rdf:Seq")

    items: list[dict[str, str]] = []
    for li in seq.findall(f"{{{NS_RDF}}}li"):
        elem = li.find(f"{{{NS_CONTAINER}}}Item")
        if elem is None:
            raise FormatError("rdf:li has no Container:Item")
        item = {
            "semantic": elem.attrib.get(f"{{{NS_ITEM}}}Semantic", ""),
            "mime": elem.attrib.get(f"{{{NS_ITEM}}}Mime", ""),
            "length": elem.attrib.get(f"{{{NS_ITEM}}}Length", ""),
            "padding": elem.attrib.get(f"{{{NS_ITEM}}}Padding", ""),
        }
        if not item["semantic"] or not item["mime"]:
            raise FormatError("Container:Item is missing Item:Semantic or Item:Mime")
        items.append(item)
    if not items:
        raise FormatError("Container:Directory is empty")
    return items


def _camera_attrs(
    video_length: int,
    presentation_timestamp_us: int,
    compatibility: str,
) -> str:
    # Android's format specification uses the Camera prefix. Calibrated
    # ColorOS samples use GCamera for the same namespace alongside OPlus-private
    # OpCamera attributes.
    camera_prefix = "GCamera" if compatibility == "oppo" else "Camera"
    attrs = (
        f' xmlns:{camera_prefix}="{NS_CAMERA}"'
        f' {camera_prefix}:MotionPhoto="1"'
        f' {camera_prefix}:MotionPhotoVersion="1"'
        f' {camera_prefix}:MotionPhotoPresentationTimestampUs="{presentation_timestamp_us}"'
    )
    if compatibility == "oppo":
        attrs += (
            f' xmlns:OpCamera="{NS_OP_CAMERA}"'
            f' OpCamera:MotionPhotoPrimaryPresentationTimestampUs="{presentation_timestamp_us}"'
            ' OpCamera:MotionPhotoOwner="oplus"'
            ' OpCamera:OLivePhotoVersion="2"'
            f' OpCamera:VideoLength="{video_length}"'
            ' OpCamera:MotionPhotoEnable="True"'
            ' OpCamera:MotionPhotoEditorFlag="1"'
        )
    return attrs


def make_primary_xmp(
    gain_length: int,
    video_length: int | None = None,
    video_mime: str = "video/mp4",
    presentation_timestamp_us: int = -1,
    compatibility: str = "standard",
) -> bytes:
    """Build Ultra HDR GContainer XMP, optionally including MotionPhoto."""
    if gain_length <= 0:
        raise ValueError("gain_length must be positive")
    if video_length is not None and video_length <= 0:
        raise ValueError("video_length must be positive")
    if compatibility not in {"standard", "oppo"}:
        raise ValueError("compatibility must be 'standard' or 'oppo'")

    camera_attrs = (
        _camera_attrs(video_length, presentation_timestamp_us, compatibility)
        if video_length is not None
        else ""
    )

    motion_item = ""
    if video_length is not None:
        padding = ' Item:Padding="0"' if compatibility == "oppo" else ""
        motion_item = (
            '<rdf:li rdf:parseType="Resource"><Container:Item '
            'Item:Semantic="MotionPhoto" '
            f'Item:Mime="{video_mime}" Item:Length="{video_length}"{padding}/>'
            "</rdf:li>"
        )

    if compatibility == "oppo":
        primary_item = (
            '<rdf:li rdf:parseType="Resource"><Container:Item '
            'Item:Semantic="Primary" Item:Mime="image/jpeg" '
            'Item:Length="0" Item:Padding="0"/></rdf:li>'
        )
        gain_item = (
            '<rdf:li rdf:parseType="Resource"><Container:Item '
            'Item:Semantic="GainMap" Item:Mime="image/jpeg" '
            f'Item:Length="{gain_length}" Item:Padding="0"/></rdf:li>'
        )
    else:
        primary_item = (
            '<rdf:li rdf:parseType="Resource"><Container:Item '
            'Item:Semantic="Primary" Item:Mime="image/jpeg"/></rdf:li>'
        )
        gain_item = (
            '<rdf:li rdf:parseType="Resource"><Container:Item '
            'Item:Semantic="GainMap" Item:Mime="image/jpeg" '
            f'Item:Length="{gain_length}"/></rdf:li>'
        )

    xml = (
        f'<x:xmpmeta xmlns:x="{NS_X}"><rdf:RDF xmlns:rdf="{NS_RDF}">'
        f'<rdf:Description xmlns:Container="{NS_CONTAINER}" xmlns:Item="{NS_ITEM}" '
        f'xmlns:hdrgm="{NS_HDRGM}" hdrgm:Version="1.0"{camera_attrs}>'
        "<Container:Directory><rdf:Seq>"
        f"{primary_item}{gain_item}"
        f"{motion_item}</rdf:Seq></Container:Directory>"
        "</rdf:Description></rdf:RDF></x:xmpmeta>"
    )
    encoded = xml.encode("utf-8")
    if len(XMP_HEADER) + len(encoded) + 2 > 0xFFFF:
        raise FormatError("generated XMP is too large for one JPEG APP1 segment")
    parse_container_items(encoded)
    return encoded


def make_sdr_motion_xmp(
    video_length: int,
    video_mime: str = "video/mp4",
    presentation_timestamp_us: int = -1,
    compatibility: str = "standard",
) -> bytes:
    """Build Motion Photo XMP for a primary JPEG without a gain map."""
    if video_length <= 0:
        raise ValueError("video_length must be positive")
    if compatibility not in {"standard", "oppo"}:
        raise ValueError("compatibility must be 'standard' or 'oppo'")

    camera_attrs = _camera_attrs(video_length, presentation_timestamp_us, compatibility)
    if compatibility == "oppo":
        primary_extra = ' Item:Length="0" Item:Padding="0"'
        motion_extra = ' Item:Padding="0"'
    else:
        primary_extra = ""
        motion_extra = ""
    xml = (
        f'<x:xmpmeta xmlns:x="{NS_X}"><rdf:RDF xmlns:rdf="{NS_RDF}">'
        f'<rdf:Description xmlns:Container="{NS_CONTAINER}" xmlns:Item="{NS_ITEM}"'
        f"{camera_attrs}><Container:Directory><rdf:Seq>"
        '<rdf:li rdf:parseType="Resource"><Container:Item '
        f'Item:Semantic="Primary" Item:Mime="image/jpeg"{primary_extra}/></rdf:li>'
        '<rdf:li rdf:parseType="Resource"><Container:Item '
        f'Item:Semantic="MotionPhoto" Item:Mime="{video_mime}" '
        f'Item:Length="{video_length}"{motion_extra}/></rdf:li>'
        "</rdf:Seq></Container:Directory></rdf:Description></rdf:RDF></x:xmpmeta>"
    )
    encoded = xml.encode("utf-8")
    if len(XMP_HEADER) + len(encoded) + 2 > 0xFFFF:
        raise FormatError("generated SDR Motion Photo XMP is too large")
    parse_container_items(encoded)
    return encoded


def make_app_segment(marker: int, payload: bytes) -> bytes:
    """Wrap payload bytes in a JPEG APP marker segment."""
    if not 0 <= marker <= 0xFF:
        raise ValueError("invalid JPEG marker")
    length = len(payload) + 2
    if length > 0xFFFF:
        raise FormatError("JPEG APP segment exceeds 65535 bytes")
    return b"\xff" + bytes([marker]) + struct.pack(">H", length) + payload


def make_xmp_segment(xml: bytes) -> bytes:
    """Build an APP1 XMP JPEG segment."""
    return make_app_segment(0xE1, XMP_HEADER + xml)


def build_mpf(primary_size: int, gain_size: int, mpf_marker_start: int) -> bytes:
    """Build the two-image MPF APP2 segment used by Ultra HDR."""
    if primary_size <= 0 or gain_size <= 0:
        raise ValueError("MPF image sizes must be positive")
    tiff_start = mpf_marker_start + 8  # FF E2 + length + 'MPF\0'
    secondary_offset = primary_size - tiff_start
    if secondary_offset <= 0:
        raise FormatError("computed MPF secondary offset is not positive")

    payload = io.BytesIO()
    payload.write(b"MPF\x00")
    payload.write(b"MM\x00\x2a")
    payload.write(struct.pack(">I", 8))
    payload.write(struct.pack(">H", 3))
    payload.write(struct.pack(">HHI", 0xB000, 7, 4))
    payload.write(b"0100")
    payload.write(struct.pack(">HHII", 0xB001, 4, 1, 2))
    payload.write(struct.pack(">HHI", 0xB002, 7, 32))
    payload.write(struct.pack(">I", 50))
    payload.write(struct.pack(">I", 0))
    payload.write(struct.pack(">IIIHH", 0x0030000, primary_size, 0, 0, 0))
    payload.write(struct.pack(">IIIHH", 0, gain_size, secondary_offset, 0, 0))
    result = make_app_segment(0xE2, payload.getvalue())
    if len(result) != 90:
        raise AssertionError(f"unexpected MPF segment size {len(result)}")
    return result


def build_single_image_mpf(primary_size: int) -> bytes:
    """Build the one-image Baseline MP Primary segment used by SDR Motion Photos."""
    if primary_size <= 0:
        raise ValueError("MPF primary image size must be positive")
    payload = io.BytesIO()
    payload.write(b"MPF\x00")
    payload.write(b"MM\x00\x2a")
    payload.write(struct.pack(">I", 8))
    payload.write(struct.pack(">H", 3))
    payload.write(struct.pack(">HHI", 0xB000, 7, 4))
    payload.write(b"0100")
    payload.write(struct.pack(">HHII", 0xB001, 4, 1, 1))
    payload.write(struct.pack(">HHI", 0xB002, 7, 16))
    payload.write(struct.pack(">I", 50))
    payload.write(struct.pack(">I", 0))
    payload.write(struct.pack(">IIIHH", 0x00030000, primary_size, 0, 0, 0))
    result = make_app_segment(0xE2, payload.getvalue())
    if len(result) != 74:
        raise AssertionError(f"unexpected one-image MPF segment size {len(result)}")
    return result


def parse_mpf(data: bytes, segment: Segment) -> dict[str, object]:
    """Parse an MPF APP2 segment and return its TIFF offset and MPEntry list."""
    payload = segment_payload(data, segment)
    if not payload.startswith(b"MPF\x00") or len(payload) < 16:
        raise FormatError("invalid MPF signature")
    tiff = payload[4:]
    if tiff[:4] == b"MM\x00\x2a":
        endian = ">"
    elif tiff[:4] == b"II\x2a\x00":
        endian = "<"
    else:
        raise FormatError("invalid MPF TIFF byte order/header")
    ifd_offset = struct.unpack_from(endian + "I", tiff, 4)[0]
    if ifd_offset + 2 > len(tiff):
        raise FormatError("MPF IFD offset is out of bounds")
    count = struct.unpack_from(endian + "H", tiff, ifd_offset)[0]
    tags: dict[int, tuple[int, int, int]] = {}
    cursor = ifd_offset + 2
    for _ in range(count):
        if cursor + 12 > len(tiff):
            raise FormatError("truncated MPF IFD entry")
        tag, typ, n = struct.unpack_from(endian + "HHI", tiff, cursor)
        value_raw = tiff[cursor + 8 : cursor + 12]
        val = struct.unpack(endian + "I", value_raw)[0]
        tags[tag] = (typ, n, val)
        cursor += 12
    if 0xB001 not in tags or 0xB002 not in tags:
        raise FormatError("MPF is missing NumberOfImages or MPEntry")
    image_count = int(tags[0xB001][2])
    entry_count = tags[0xB002][1] // 16
    entry_offset = int(tags[0xB002][2])
    if image_count != entry_count or image_count < 1:
        raise FormatError("MPF image count and MPEntry count disagree")
    entries: list[dict[str, int]] = []
    for idx in range(entry_count):
        off = entry_offset + idx * 16
        if off + 16 > len(tiff):
            raise FormatError("MPF MPEntry is out of bounds")
        attr, size, data_offset, dep1, dep2 = struct.unpack_from(endian + "IIIHH", tiff, off)
        entries.append(
            {
                "attribute": attr,
                "size": size,
                "offset": data_offset,
                "dependent1": dep1,
                "dependent2": dep2,
            }
        )
    return {"tiff_start": segment.payload_start + 4, "entries": entries}


def _replace_ranges(data: bytes, replacements: Iterable[tuple[int, int, bytes]]) -> bytes:
    ordered = sorted(replacements, key=lambda item: item[0])
    out = bytearray()
    cursor = 0
    for start, end, replacement in ordered:
        if start < cursor or end < start or end > len(data):
            raise ValueError("invalid or overlapping replacement range")
        out.extend(data[cursor:start])
        out.extend(replacement)
        cursor = end
    out.extend(data[cursor:])
    return bytes(out)


def rewrite_container(
    ultrahdr: bytes,
    *,
    video: bytes | None = None,
    video_mime: str = "video/mp4",
    presentation_timestamp_us: int = -1,
    compatibility: str = "standard",
) -> bytes:
    """Normalize GContainer XMP/MPF and optionally append Motion Photo video.

    Google libultrahdr may be compiled ISO-only. In that case this function
    inserts the legacy GContainer XMP required by Motion Photo and by older
    Android/ColorOS Ultra HDR readers, while preserving ISO 21496-1 metadata.
    """
    if video is not None:
        validate_motion_video(video, video_mime)
    primary = scan_jpeg(ultrahdr, 0)
    gain = scan_jpeg(ultrahdr, primary.end)
    if gain.end != len(ultrahdr):
        raise FormatError(
            "Ultra HDR input contains unexpected trailing data or is already a Motion Photo"
        )
    actual_gain_length = gain.end - gain.start

    existing_xmps = [
        seg
        for seg in primary.segments
        if seg.marker == 0xE1
        and segment_payload(ultrahdr, seg).startswith(XMP_HEADER)
        and b"Container:Directory" in segment_payload(ultrahdr, seg)
    ]
    if len(existing_xmps) > 1:
        raise FormatError("input contains more than one GContainer XMP segment")
    if existing_xmps:
        items = parse_container_items(xmp_xml(ultrahdr, existing_xmps[0]))
        if [item["semantic"] for item in items] != ["Primary", "GainMap"]:
            raise FormatError("input GContainer must contain exactly Primary then GainMap")
        try:
            declared_gain_length = int(items[1]["length"])
        except (TypeError, ValueError) as exc:
            raise FormatError("GainMap Item:Length is missing or invalid") from exc
        if declared_gain_length != actual_gain_length:
            raise FormatError(
                f"GainMap length mismatch: XMP={declared_gain_length}, actual={actual_gain_length}"
            )

    new_xml = make_primary_xmp(
        actual_gain_length,
        len(video) if video is not None else None,
        video_mime,
        presentation_timestamp_us,
        compatibility,
    )
    new_xmp_segment = make_xmp_segment(new_xml)
    if existing_xmps:
        xmp_seg = existing_xmps[0]
        with_xmp = _replace_ranges(
            ultrahdr[: primary.end], [(xmp_seg.start, xmp_seg.end, new_xmp_segment)]
        )
    else:
        # Place XMP after JFIF/Exif and before ICC/ISO/DQT.
        insertion = primary.start + 2
        for seg in primary.segments:
            payload = segment_payload(ultrahdr, seg)
            if seg.start != insertion:
                break
            if seg.marker == 0xE0 or (seg.marker == 0xE1 and payload.startswith(b"Exif\x00\x00")):
                insertion = seg.end
                continue
            break
        with_xmp = _replace_ranges(
            ultrahdr[: primary.end], [(insertion, insertion, new_xmp_segment)]
        )
    primary_after_xmp = scan_jpeg(with_xmp, 0)
    mpf_seg = find_mpf_segment(with_xmp, primary_after_xmp)
    new_mpf = build_mpf(primary_after_xmp.end, actual_gain_length, mpf_seg.start)
    final_primary = _replace_ranges(with_xmp, [(mpf_seg.start, mpf_seg.end, new_mpf)])
    if len(final_primary) != primary_after_xmp.end:
        raise AssertionError("MPF replacement unexpectedly changed primary JPEG length")
    return final_primary + ultrahdr[gain.start : gain.end] + (video or b"")


def ensure_ultrahdr_container(ultrahdr: bytes, compatibility: str = "standard") -> bytes:
    """Ensure a still Ultra HDR JPEG has valid GContainer XMP and MPF."""
    return rewrite_container(ultrahdr, compatibility=compatibility)


def merge_motion_photo(
    ultrahdr: bytes,
    video: bytes,
    *,
    video_mime: str = "video/mp4",
    presentation_timestamp_us: int = -1,
    compatibility: str = "standard",
) -> bytes:
    """Append video to a two-image Ultra HDR JPEG and update all offsets."""
    return rewrite_container(
        ultrahdr,
        video=video,
        video_mime=video_mime,
        presentation_timestamp_us=presentation_timestamp_us,
        compatibility=compatibility,
    )


def merge_sdr_motion_photo(
    primary_jpeg: bytes,
    video: bytes,
    *,
    video_mime: str = "video/mp4",
    presentation_timestamp_us: int = -1,
    compatibility: str = "standard",
) -> bytes:
    """Combine one SDR JPEG and video using GContainer plus a one-image MPF."""
    validate_motion_video(video, video_mime)
    primary = scan_jpeg(primary_jpeg)
    if primary.end != len(primary_jpeg):
        raise FormatError("SDR primary input must contain exactly one JPEG and no trailing data")
    removals: list[tuple[int, int, bytes]] = []
    for segment in primary.segments:
        payload = segment_payload(primary_jpeg, segment)
        if (
            segment.marker == 0xE2
            and payload.startswith(b"MPF\x00")
            or (
                segment.marker == 0xE1
                and payload.startswith(XMP_HEADER)
                and (b"Container:Directory" in payload or b"MotionPhoto" in payload)
            )
        ):
            removals.append((segment.start, segment.end, b""))
    stripped = _replace_ranges(primary_jpeg, removals)
    stripped_primary = scan_jpeg(stripped)
    xml = make_sdr_motion_xmp(
        len(video),
        video_mime=video_mime,
        presentation_timestamp_us=presentation_timestamp_us,
        compatibility=compatibility,
    )
    xmp_segment = make_xmp_segment(xml)
    xmp_insertion = stripped_primary.start + 2
    for segment in stripped_primary.segments:
        payload = segment_payload(stripped, segment)
        if segment.start != xmp_insertion:
            break
        if segment.marker == 0xE0 or (
            segment.marker == 0xE1 and payload.startswith(b"Exif\x00\x00")
        ):
            xmp_insertion = segment.end
            continue
        break
    with_xmp = _replace_ranges(stripped, [(xmp_insertion, xmp_insertion, xmp_segment)])
    after_xmp = scan_jpeg(with_xmp)
    mpf_insertion = after_xmp.start + 2
    for segment in after_xmp.segments:
        if segment.start != mpf_insertion or not 0xE0 <= segment.marker <= 0xEF:
            break
        mpf_insertion = segment.end
    placeholder = build_single_image_mpf(1)
    with_placeholder = _replace_ranges(with_xmp, [(mpf_insertion, mpf_insertion, placeholder)])
    final_primary_size = scan_jpeg(with_placeholder).end
    actual_mpf = build_single_image_mpf(final_primary_size)
    final_primary = _replace_ranges(
        with_placeholder,
        [(mpf_insertion, mpf_insertion + len(placeholder), actual_mpf)],
    )
    if scan_jpeg(final_primary).end != len(final_primary):
        raise AssertionError("SDR Motion Photo primary size shifted during MPF replacement")
    return final_primary + video
