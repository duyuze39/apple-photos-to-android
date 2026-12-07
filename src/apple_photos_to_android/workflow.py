"""Shared bounded I/O, metadata, toolchain discovery, and video verification."""

from __future__ import annotations

import hashlib
import importlib.metadata
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from fractions import Fraction
from pathlib import Path
from typing import Any, NoReturn

from .video_color import COLOR_NAMES

META_TAGS = [
    "ContentIdentifier",
    "DateTimeOriginal",
    "CreateDate",
    "HDRGainMapVersion",
    "HDRGainMapHeadroom",
    "HDRHeadroom",
    "HDRGain",
    "ProfileDescription",
    "Orientation",
    "ImageWidth",
    "ImageHeight",
    "ColorPrimaries",
    "TransferCharacteristics",
    "MatrixCoefficients",
    "VideoFullRangeFlag",
    "Rotation",
    "CompressorID",
    "AudioFormat",
    "AudioChannels",
]

_INSTALL_HINTS = {
    "exiftool": (
        "Install ExifTool >= 13.49 (e.g. `brew install exiftool` on macOS, or use Docker)."
    ),
    "ultrahdr_app": (
        "Install/build Google libultrahdr >= 2.0.0 (`brew install libultrahdr` on macOS or "
        "build from source per docs/setup.md, or use the Docker image)."
    ),
    "ffmpeg": ("Install FFmpeg with an AAC encoder (`brew install ffmpeg` / apt / Docker image)."),
}


class WorkflowError(RuntimeError):
    """Structured error carrying a machine-readable code."""

    def __init__(self, code: str, message: str) -> None:
        self.code = code
        super().__init__(message)


def fail(code: str, message: str) -> NoReturn:
    """Raise a structured WorkflowError."""
    raise WorkflowError(code, message)


def digest(path: str | Path) -> str:
    """Compute SHA-256 hex digest for a file without loading it all into memory."""
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for chunk in iter(lambda: f.read(1024 * 1024), b""):
            h.update(chunk)
    return h.hexdigest()


def object_hash(value: Any) -> str:
    """Deterministic SHA-256 over a JSON-serializable Python structure."""
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, ensure_ascii=False).encode("utf-8")
    ).hexdigest()


def engine_hash() -> str:
    """Hash all package source modules recursively (excluding tests/caches)."""
    root = Path(__file__).resolve().parent
    files = sorted(
        p
        for p in root.rglob("*.py")
        if "__pycache__" not in p.parts and not p.stem.endswith("_test")
    )
    return object_hash({str(p.relative_to(root)): digest(p) for p in files})


def write_json(path: str | Path, data: Any) -> None:
    """Atomically write JSON with fsync."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(prefix=".json-", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, ensure_ascii=False, indent=2)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, target)
    finally:
        if Path(tmp).exists():
            Path(tmp).unlink()


def command(args: list[str | Path], timeout: int = 300) -> str:
    """Run an external command and return stdout, raising TOOL_FAILED on non-zero exit."""
    result = subprocess.run(
        [str(item) for item in args],
        capture_output=True,
        text=True,
        timeout=timeout,
    )
    if result.returncode:
        fail("TOOL_FAILED", result.stderr[-1800:] or result.stdout[-1800:])
    return result.stdout


def resolve_executable(
    name: str,
    env_var: str,
    explicit: str | Path | None = None,
) -> str:
    """Resolve an external binary from explicit path, env var, or PATH."""
    candidate = (
        str(explicit) if explicit is not None else (os.getenv(env_var) or shutil.which(name))
    )
    if not candidate:
        hint = _INSTALL_HINTS.get(name, "")
        fail("DEPENDENCY_MISSING", f"{name} not found: set {env_var} or --config JSON. {hint}")
    resolved = shutil.which(candidate) if not os.path.isabs(candidate) else candidate
    if not resolved or not Path(resolved).is_file() or not os.access(resolved, os.X_OK):
        fail("DEPENDENCY_MISSING", f"{name} is not executable: {candidate}")
    return str(Path(resolved).resolve())


def toolchain(config: dict[str, Any] | str | Path | None = None) -> dict[str, Any]:
    """Validate and record resolved external binaries and Python package versions."""
    if isinstance(config, dict):
        conf = config
    elif config:
        conf = json.loads(Path(config).read_text(encoding="utf-8"))
    else:
        conf = {}

    result: dict[str, Any] = {}
    for name, env in [
        ("exiftool", "EXIFTOOL"),
        ("ultrahdr_app", "ULTRAHDR_APP"),
        ("ffmpeg", "FFMPEG"),
    ]:
        result[name] = resolve_executable(name, env, conf.get(name))

    for pkg in ("numpy", "Pillow", "pillow-heif"):
        try:
            result[pkg] = importlib.metadata.version(pkg)
        except importlib.metadata.PackageNotFoundError:
            fail("DEPENDENCY_MISSING", f"{pkg} is missing in this Python environment")

    result["exiftool_version"] = command([result["exiftool"], "-ver"]).strip()
    result["ffmpeg_version"] = command([result["ffmpeg"], "-version"]).splitlines()[0]

    probe = subprocess.run(
        [result["ultrahdr_app"]],
        capture_output=True,
        text=True,
        timeout=30,
    )
    match = re.search(r"lib version:\s*v?(\d+)\.(\d+)\.(\d+)", probe.stdout + probe.stderr)
    if not match or tuple(map(int, match.groups())) < (2, 0, 0):
        fail("DEPENDENCY_VERSION", "libultrahdr 2.0.0+ required")
    result["ultrahdr_version"] = ".".join(match.groups())
    result["binary_sha256"] = {
        name: digest(result[name]) for name in ("exiftool", "ultrahdr_app", "ffmpeg")
    }
    return result


def metadata(path: str | Path, exiftool: str) -> dict[str, Any]:
    """Read bounded tag metadata via ExifTool JSON output."""
    try:
        output = command(
            [exiftool, "-j", "-q", "-n", "-G1", "-a", *(f"-{t}" for t in META_TAGS), str(path)]
        )
        return json.loads(output)[0]
    except (ValueError, IndexError):
        fail("METADATA_INVALID", str(path))


def values(meta: dict[str, Any], tag: str) -> list[Any]:
    """Return all metadata values matching tag name regardless of group prefix."""
    target = tag.lower()
    return [v for k, v in meta.items() if k.split(":")[-1].lower() == target]


def value(meta: dict[str, Any], tag: str, default: Any = None) -> Any:
    """Return the first matching tag value or default."""
    found = values(meta, tag)
    return found[0] if found else default


def content_id(meta: dict[str, Any]) -> str:
    """Extract normalized Apple Live Photo file-level ContentIdentifier.

    VideoKeys is a track-level identifier and may legitimately differ from the
    file-level pairing identifier stored under Apple/MakerNotes/Keys/XMP-apple-fi.
    """
    ids = {
        str(v).strip().casefold()
        for k, v in meta.items()
        if k.split(":")[-1] == "ContentIdentifier"
        and (":" not in k or k.split(":", 1)[0] in {"Apple", "MakerNotes", "Keys", "XMP-apple-fi"})
        and str(v).strip()
    }
    if len(ids) != 1:
        code = "PAIR_IDENTIFIER_MISSING" if not ids else "PAIR_IDENTIFIER_AMBIGUOUS"
        fail(code, "expected one unique ContentIdentifier")
    return next(iter(ids))


def check_pair(still: str | Path, video: str | Path, exiftool: str) -> str:
    """Verify that a still image and paired video share the same ContentIdentifier."""
    still_id = content_id(metadata(still, exiftool))
    video_id = content_id(metadata(video, exiftool))
    if still_id != video_id:
        fail("PAIR_MISMATCH", "HEIC/JPEG and MOV ContentIdentifier differ")
    return still_id


def local_file(path: str | Path) -> Path:
    """Confirm a file exists locally, is non-empty, and is not a macOS dataless cloud stub."""
    p = Path(path)
    if not p.is_file():
        fail("SOURCE_MISSING", str(p))
    stat = p.stat()
    # SF_DATALESS (0x40000000) indicates an iCloud placeholder on macOS.
    if sys.platform == "darwin" and getattr(stat, "st_flags", 0) & 0x40000000:
        fail("SOURCE_NOT_LOCAL", str(p))
    if stat.st_size <= 0:
        fail("SOURCE_EMPTY", str(p))
    return p


def clean_component(name: str) -> str:
    """Sanitize a folder name across macOS, Linux, Windows, and Android filesystems."""
    text = re.sub(r'[\x00-\x1f<>:"/\\|?*]', "_", str(name)).strip(" .")
    if not text or text in (".", ".."):
        text = "Untitled"
    if re.fullmatch(r"(?i)(con|prn|aux|nul|com[1-9]|lpt[1-9])", text):
        text = "_" + text
    while len(text.encode("utf-8")) > 160:
        text = text[:-1]
    return text


def video_metadata(
    path: str | Path,
    exiftool: str,
    ffmpeg: str | None = None,
) -> dict[str, Any]:
    """Read video metadata and probe decoded primary-track CICP fields via FFmpeg."""
    meta = metadata(path, exiftool)
    keys = (
        "ColorPrimaries",
        "TransferCharacteristics",
        "MatrixCoefficients",
        "VideoFullRangeFlag",
        "Rotation",
        "CompressorID",
        "AudioFormat",
        "AudioChannels",
    )
    result: dict[str, Any] = {k: value(meta, k) for k in keys}
    if ffmpeg:
        proc = subprocess.run(
            [
                ffmpeg,
                "-nostdin",
                "-v",
                "info",
                "-noautorotate",
                "-i",
                str(path),
                "-map",
                "0:v:0",
                "-vf",
                "showinfo",
                "-frames:v",
                "1",
                "-an",
                "-f",
                "null",
                "-",
            ],
            capture_output=True,
            text=True,
            timeout=120,
        )
        if proc.returncode:
            fail("VIDEO_COLOR_PROBE_FAILED", proc.stderr[-1000:])
        matches = re.findall(
            r"color_range:(\S+) color_space:(\S+) color_primaries:(\S+) color_trc:(\S+)",
            proc.stderr,
        )
        if not matches:
            fail("VIDEO_COLOR_PROBE_FAILED", "no decoded primary-track color information")
        rng, matrix, primaries, transfer = matches[0]
        for tag, kind, name in [
            ("ColorPrimaries", "primaries", primaries),
            ("TransferCharacteristics", "transfer", transfer),
            ("MatrixCoefficients", "matrix", matrix),
        ]:
            if name in ("unknown", "unspecified"):
                result[tag] = None
            else:
                codes = [k for k, v in COLOR_NAMES[kind].items() if v == name]
                if len(codes) != 1:
                    fail("VIDEO_COLOR_UNSUPPORTED", f"{kind}: {name}")
                result[tag] = codes[0]
        if rng in ("pc", "tv"):
            result["VideoFullRangeFlag"] = int(rng == "pc")
        elif rng in ("unknown", "unspecified"):
            result["VideoFullRangeFlag"] = None
        else:
            fail("VIDEO_COLOR_UNSUPPORTED", f"range: {rng}")
    return result


def frame_packets(path: str | Path, ffmpeg: str) -> list[tuple[str, str, str]]:
    """Return rational PTS, DTS, and packet hash for every primary-track video packet."""
    text = command(
        [
            ffmpeg,
            "-nostdin",
            "-v",
            "error",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-c:v",
            "copy",
            "-f",
            "framehash",
            "-",
        ]
    )
    tb = re.search(r"#tb 0: (\d+)/(\d+)", text)
    if not tb:
        fail("VIDEO_PACKET_AUDIT", "missing video time base")
    assert tb is not None
    scale = Fraction(int(tb[1]), int(tb[2]))
    packets: list[tuple[str, str, str]] = []
    for line in text.splitlines():
        if line and not line.startswith("#"):
            parts = line.split(",")
            packets.append(
                (str(int(parts[1]) * scale), str(int(parts[2]) * scale), parts[-1].strip())
            )
    return packets


def elementary_units(path: str | Path, ffmpeg: str, codec: str | None) -> list[str]:
    """Hash every NAL payload, including SEI/Dolby units, in byte-stream order."""
    hevc = codec in ("hvc1", "hev1", "dvh1", "dvhe")
    bsf = "hevc_mp4toannexb" if hevc else "h264_mp4toannexb"
    fmt = "hevc" if hevc else "h264"
    hashes: list[str] = []
    buffer = b""
    pattern = re.compile(rb"\x00\x00(?:\x00)?\x01")
    with tempfile.TemporaryFile() as errors:
        proc = subprocess.Popen(
            [
                ffmpeg,
                "-nostdin",
                "-v",
                "error",
                "-i",
                str(path),
                "-map",
                "0:v:0",
                "-c:v",
                "copy",
                "-bsf:v",
                bsf,
                "-f",
                fmt,
                "-",
            ],
            stdout=subprocess.PIPE,
            stderr=errors,
        )
        assert proc.stdout is not None
        try:
            while True:
                chunk = proc.stdout.read(1024 * 1024)
                if not chunk:
                    break
                buffer += chunk
                matches = list(pattern.finditer(buffer))
                if len(matches) > 1:
                    for a, b in zip(matches, matches[1:], strict=False):
                        unit = buffer[a.end() : b.start()]
                        if unit:
                            hashes.append(hashlib.sha256(unit).hexdigest())
                    buffer = buffer[matches[-1].start() :]
                if len(buffer) > 64 * 1024 * 1024:
                    fail("VIDEO_NAL_INVALID", "NAL unit exceeded bounded buffer")
            matches = list(pattern.finditer(buffer))
            if matches:
                unit = buffer[matches[-1].end() :]
                if unit:
                    hashes.append(hashlib.sha256(unit).hexdigest())
            if proc.wait(timeout=120) != 0:
                fail("VIDEO_NAL_INVALID", "elementary stream extraction failed")
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
    if not hashes:
        fail("VIDEO_NAL_INVALID", "empty elementary stream")
    return hashes


def verify_video(source: str | Path, output: str | Path, tools: dict[str, Any]) -> None:
    """Verify decodability, color tags, audio AAC, packet timestamps, and coded NAL payloads."""
    command(
        [
            tools["ffmpeg"],
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-i",
            str(output),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-f",
            "null",
            "-",
        ]
    )
    src_meta = video_metadata(source, tools["exiftool"], tools["ffmpeg"])
    out_meta = video_metadata(output, tools["exiftool"], tools["ffmpeg"])
    for tag in (
        "ColorPrimaries",
        "TransferCharacteristics",
        "MatrixCoefficients",
        "VideoFullRangeFlag",
        "Rotation",
        "CompressorID",
    ):
        if (src_meta[tag] or 0) != (out_meta[tag] or 0):
            fail("VIDEO_METADATA_CHANGED", tag)
    if src_meta["AudioFormat"] is not None and (
        out_meta["AudioFormat"] != "mp4a" or out_meta["AudioChannels"] not in (1, 2)
    ):
        fail("VIDEO_AUDIO_INVALID", "AAC mono/stereo required")

    packets_src = frame_packets(source, tools["ffmpeg"])
    packets_out = frame_packets(output, tools["ffmpeg"])
    if packets_src != packets_out:
        if [(x[0], x[1]) for x in packets_src] != [(x[0], x[1]) for x in packets_out]:
            fail("VIDEO_TIMESTAMPS_CHANGED", "video PTS/DTS changed during remux")
        if elementary_units(source, tools["ffmpeg"], src_meta["CompressorID"]) != elementary_units(
            output, tools["ffmpeg"], out_meta["CompressorID"]
        ):
            fail(
                "VIDEO_PACKETS_CHANGED",
                "coded NAL data or metadata changed after container-framing normalization",
            )
