# apple-photos-to-android (`ap2a`)

[![CI](https://github.com/duyuze39/apple-photos-to-android/actions/workflows/ci.yml/badge.svg)](https://github.com/duyuze39/apple-photos-to-android/actions/workflows/ci.yml)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

[简体中文](README.zh-CN.md) | **English**

**End-to-end, deterministic Apple Photos / iCloud migration to Android — preserving Apple HDR gain maps as Ultra HDR, Live Photos as native OEM Motion Photos, capture metadata, and album structure, backed by independent post-run audits.**

Most open-source tools solve only one half of switching from iPhone to Android: library exporters (`osxphotos`, `icloudpd`) stop at raw `.HEIC` + `.MOV` pairs, while photo converters focus on single-folder format muxing without library-scale planning, color-safe video audits, or Chinese flagship compatibility. `ap2a` bridges the entire pipeline from read-only source to verified Android `DCIM/` + `Pictures/` delivery.

---

## Ecosystem Comparison

| Project | Library / Album Routing | Apple HDR Gain Map -> Ultra HDR | OEM Live Photo Calibration | Audio / Video Stream Audit | Resumable & Independent Audit |
|---|---|---|---|---|---|
| `osxphotos` / `icloudpd` | Yes | No | No | No | Export only |
| `MotionPhoto2` / `Live2MotionPhotos` | No | No | Standard Android | Basic remux | No |
| `Apple-photo-to-UltraHDR-motion-photo` | No | Yes | Standard Android | Basic | No |
| `video-to-live-photo-honor` | No | No | HONOR v2 trailer | No | No |
| **`ap2a` (`apple-photos-to-android`)** | **Yes (`Photos.sqlite`, folder, manifest)** | **Yes (Rec.709 -> log2 gain + ISO 21496-1)** | **`standard`, `oppo`, `honor` + plugin API** | **CICP color + PTS/DTS + NAL hashes** | **Yes (`plan -> run -> audit`)** |

---

## Architecture & Container Layouts

```mermaid
flowchart LR
    S["Source (Read-Only)<br/>.photoslibrary / Folder / Manifest"] --> P["ap2a plan<br/>Snapshot + ContentIdentifier Pair + Route"]
    P -->|"plan.json (SHA-256 sealed)"| R["ap2a run --workers N<br/>Convert + Verify + Atomic Publish"]
    R -->|"canonical/ + results/"| D["Delivery Root<br/>DCIM/Camera + Pictures/"]
    S --> A["ap2a audit<br/>Independent Oracle Re-check"]
    D --> A
```

**Generated file structures:**

- **`standard` & `oppo` (Motion Photo 1.0 / ProXDR O-Live)**:
  `[Primary JPEG (ICC + EXIF + GContainer/ISO 21496-1 + MPF)]` + `[GainMap JPEG]` + `[Normalized MP4 (EOF)]`
- **`honor` (MagicOS v2 LIVE, experimental)**:
  `[Primary JPEG (ICC + EXIF + GContainer/ISO 21496-1 + MPF)]` + `[GainMap JPEG]` + `[Normalized MP4]` + `[60-byte ASCII v2 LIVE footer]`

---

## Quick Start

### 1. Docker (Fastest Cross-Platform Setup)

No need to compile `libultrahdr` or upgrade system `ExifTool` manually:

```bash
docker build -t ap2a:latest .
docker run --rm ap2a:latest doctor

# Plan, run concurrently, and audit a local folder
docker run --rm \
  -v /path/to/exported_photos:/data/input:ro \
  -v /path/to/work:/data/work \
  -v /path/to/delivery:/data/output \
  ap2a:latest plan --input /data/input --target oppo --work /data/work --output /data/output --limit 30

docker run --rm \
  -v /path/to/exported_photos:/data/input:ro \
  -v /path/to/work:/data/work \
  -v /path/to/delivery:/data/output \
  ap2a:latest run --work /data/work --workers 4

docker run --rm \
  -v /path/to/exported_photos:/data/input:ro \
  -v /path/to/work:/data/work \
  -v /path/to/delivery:/data/output \
  ap2a:latest audit --work /data/work
```

### 2. Local CLI Installation (Recommended for macOS `.photoslibrary`)

Prerequisites: Python 3.10+, **ExifTool >= 13.49**, **Google `libultrahdr` (`ultrahdr_app`) >= 2.0.0**, and **FFmpeg** (see [docs/setup.md](docs/setup.md)).

```bash
pip install -e .
ap2a doctor
ap2a profiles
```

Migrate directly from a local macOS Photos library (strictly read-only):

```bash
# 1. Start with a 30-asset trial
ap2a plan --library ~/Pictures/"Photos Library.photoslibrary" \
  --target oppo --limit 30 --work ./work --output ./delivery

# 2. Execute in parallel (re-running safely resumes from checkpoints)
ap2a run --work ./work --workers 4

# 3. Independently verify hashes, containers, EXIF, and video streams
ap2a audit --work ./work
```

Convert a single Apple HDR Live Photo pair:

```bash
ap2a convert IMG_0001.HEIC IMG_0001.jpg --video IMG_0001.MOV --compatibility oppo
ap2a verify IMG_0001.jpg --json
```

### 3. Use as an AI Agent Skill

This repository includes a clean root [SKILL.md](SKILL.md) compatible with Agent Skills workflows (Claude Code, Codex, Antigravity, etc.). An AI assistant can run `doctor -> plan --limit -> run -> audit` autonomously and inspect structured JSON diagnostics on your behalf.

---

## Device Compatibility Profiles

| Profile | Target Ecosystem | Naming Default | Status | Notes |
|---|---|---|---|---|
| `standard` | Google Photos, Pixel, Samsung, Generic Android | `IMG_YYYYMMDD_HHMMSS` | `standard` | Android Ultra HDR + Motion Photo 1.0 (`Camera:` namespace) |
| `oppo` | OPPO / ColorOS / OnePlus (ProXDR + O-Live) | `IMGYYYYMMDDHHMMSS` | `calibrated` | `GCamera` + `OpCamera` XMP, raw `oplus_12913213696\0` UserComment, two-image Ultra HDR MPF |
| `honor` | HONOR / MagicOS | `IMG_YYYYMMDD_HHMMSS` | `experimental` | Static Ultra HDR + MP4 + 60-byte `v2` LIVE footer; audio/OS variants vary by phone |

Want to add **Xiaomi HyperOS**, **vivo OriginOS**, or **Samsung One UI**? Check [CONTRIBUTING.md](CONTRIBUTING.md) — profiles are modular Python classes or third-party `entry_points` plugins.

---

## Honest Guarantees & Non-Goals

`ap2a` is engineered to fail loudly rather than lose photo fidelity silently:

- **Outputs are phone-compatible derivatives, not archival replacements**: Keep your original Apple `.HEIC` + `.MOV` pairs as your master backup.
- **No fabricated HDR**: Missing Apple MakerNote 33/48 or `HDRGainMapHeadroom` stops conversion instead of guessing brightness.
- **No silent cloud downloads or thumbnail fallbacks**: Missing iCloud-only assets (`SF_DATALESS`) or missing edited renders are reported as explicit blockers.
- **File verification != device acceptance**: `ap2a audit` proves mathematical, structural, EXIF, `libultrahdr`, and video elementary-stream fidelity. Always transfer a small trial batch via USB/exFAT without messaging-app compression and confirm playback in your target phone's gallery.

---

## Roadmap

- [ ] Apple JPEG gain-map HDR conversion (`APPLE_HDR_JPEG_UNSUPPORTED`)
- [ ] DNG / RAW embedded preview or reference development route
- [ ] Slow-motion / Loop / Bounce Live Photo variants
- [ ] Community profiles for Xiaomi HyperOS, vivo OriginOS, and Samsung One UI

## License

MIT License — see [LICENSE](LICENSE).
