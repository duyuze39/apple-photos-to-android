<div align="center">

# Apple Photos to Android (ap2a)

**Trying to switch from iPhone to Android, but stuck on tens or hundreds of gigabytes of photos? This time, it's solved.**

**Whether it's Live Photos or HDR gain maps, even the albums come over intact!**

[简体中文](README.zh-CN.md) · **English**

[What it does](#what-it-does) · [Quick start](#quick-start) · [Parameters](#parameters-and-albums) · [Compatibility](#device-compatibility) · [Comparison](#how-it-compares) · [Limits](#honest-limits)

[![CI](https://github.com/duyuze39/apple-photos-to-android/actions/workflows/ci.yml/badge.svg)](https://github.com/duyuze39/apple-photos-to-android/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/duyuze39/apple-photos-to-android)](https://github.com/duyuze39/apple-photos-to-android/releases)
[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/downloads/)
[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)

<img src="assets/banner-en.png" width="880" alt="Diagram: an apple on the left and an Android robot on the right. Photos move from a library onto a phone. Three staggered tags: Live Photos kept, HDR kept, album categories kept. Not a photograph.">

</div>

## What it does

- **Live Photos become Motion Photos.** On standard Android and OPPO they still play. HONOR / MagicOS stays experimental, so confirm a small batch on the phone first.
- **HDR gain maps become Ultra HDR.** The Android gallery still shows the HDR. If a photo has no HDR data, conversion stops instead of inventing a brightness.
- **Album categories are kept.** Photos that were in an album stay grouped that way. Capture dates stay with them.
- **A Photos library can be the input.** A Mac Photos library (`.photoslibrary`), an exported folder, or a manifest. Source files are not modified.
- **A migration can be tried, resumed, and checked.** `plan --limit` tries a small batch, `run` continues after a stop, and `audit` checks the result on its own.
- **It can run as an Agent Skill.** [`SKILL.md`](SKILL.md) has an assistant check the tools, try a batch, run the migration, and check the result.

## Quick start

A local run needs Python 3.10+, ExifTool 13.49 or newer, Google `libultrahdr` (`ultrahdr_app`) 2.0.0 or newer, and FFmpeg. There is no PyPI package yet. Homebrew, `uv`, and `pipx` installs are in [docs/setup.md](docs/setup.md).

`ap2a doctor` checks those tools before a migration. `--work` and `--output` have to be empty directories, separate from the source.

```bash
git clone https://github.com/duyuze39/apple-photos-to-android.git
cd apple-photos-to-android
pip install -e .

ap2a doctor
ap2a profiles

# Trial 30 assets. Swap oppo for standard or honor when that is the phone.
ap2a plan --library ~/Pictures/"Photos Library.photoslibrary" \
  --target oppo --limit 30 --work ./work --output ./delivery
ap2a run --work ./work --workers 4
ap2a audit --work ./work
```

A folder export uses `--input` instead of `--library`. A JSON catalog uses `--manifest`.

One pair, without planning a whole library:

```bash
ap2a convert IMG_0001.HEIC IMG_0001.jpg --video IMG_0001.MOV --compatibility oppo
ap2a verify IMG_0001.jpg --json
```

### Docker

Use Docker when you would rather not install ExifTool, `libultrahdr`, and FFmpeg on the host. The first `docker build` compiles them into the image (Python 3.12, ExifTool 13.59, FFmpeg, `libultrahdr` 2.0.0). Reading a macOS `.photoslibrary` directly is more reliable with the local install above. Docker fits an exported folder or a manifest.

```bash
docker build -t ap2a:latest .
docker run --rm ap2a:latest doctor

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

### As an Agent Skill

Point an assistant that reads [Agent Skills](SKILL.md) at this repository. It should run `doctor`, then `plan --limit`, then `run`, then `audit`, and report blockers from the JSON instead of inventing a conversion.

## How a migration runs

```mermaid
flowchart LR
    S["Read-only source<br/>.photoslibrary, folder,<br/>or manifest"] --> P["ap2a plan<br/>snapshot, pair, route"]
    P -->|"checksummed plan.json"| R["ap2a run --workers N<br/>convert and write"]
    R --> D["Delivery<br/>DCIM/ and Pictures/"]
    S --> A["ap2a audit<br/>independent re-check"]
    D --> A
```

What each file contains:

- **`standard` and `oppo`:** primary JPEG (ICC, EXIF, GContainer / ISO 21496-1, MPF), then the gain-map JPEG, then an MP4 through the end of the file.
- **`honor` (experimental):** the same still and gain map, then an MP4, then a 60-byte ASCII `v2` LIVE footer. The video stops before the end of the file, so this is not Android Motion Photo 1.0.

## Parameters and albums

### Target

`--target` on `plan`, or `--compatibility` on `convert`.

- `standard` follows Google Ultra HDR and Android Motion Photo 1.0. Default names look like `IMG_YYYYMMDD_HHMMSS`. Suited to Google Photos, Pixel, Samsung, and generic Android.
- `oppo` is the ColorOS calibration. Default names look like `IMGYYYYMMDDHHMMSS`. It keeps the two-image Ultra HDR MPF, writes `GCamera` / `OpCamera` XMP and a byte-exact `oplus_12913213696\0` marker, and keeps the Live Photo audio.
- `honor` is experimental. It keeps a static Ultra HDR, appends an MP4, and adds HONOR's 60-byte `v2` LIVE footer. The cover frame is aligned to a one-second preview window from decoded timestamps. Audio and the pause at each end differ across MagicOS versions, so trial a small batch on the phone first.

### Where albums go

`--album-mode` chooses the folders.

- `albums-only` (default). A photo in a user album is written only under `Pictures/<album>/`, once for each album it belongs to. A screenshot that is not in another album goes to `Pictures/Screenshots/`. Everything else goes to `DCIM/Camera/`.
- `camera-and-albums`. Photos that are not screenshots are also copied to `DCIM/Camera/`, so the camera roll keeps a full timeline, and they stay in `Pictures/<album>/` when they belong to albums. Screenshots are not copied into `DCIM/Camera/`. A screenshot that is not in an album goes to `Pictures/Screenshots/`.
- `flat-camera`. User albums are ignored. Ordinary photos go to `DCIM/Camera/`. Screenshots go to `Pictures/Screenshots/`.

### Workers and file names

- `--workers 4` converts in parallel. The default is 1. `--workers 0` chooses a count on its own, capped at 4. Running `run` again resumes from checkpoints.
- `--naming profile` (default) uses that profile's own pattern: compact `IMGYYYYMMDDHHMMSS` for `oppo`, underscored `IMG_YYYYMMDD_HHMMSS` for `standard` and `honor`. `compact` and `underscored` override every profile. Standalone videos use the prefix `VID`. Two files in the same second get `_01`, `_02`, and so on.

## Device compatibility

| Profile | Phones | Default names | Status | Notes |
|---|---|---|---|---|
| `standard` | Google Photos, Pixel, Samsung, generic Android | `IMG_YYYYMMDD_HHMMSS` | `standard` | Android Ultra HDR and Motion Photo 1.0 (`Camera:` namespace) |
| `oppo` | OPPO / ColorOS / OnePlus (ProXDR and O-Live) | `IMGYYYYMMDDHHMMSS` | `calibrated` | `GCamera` and `OpCamera` XMP, raw `oplus_12913213696\0` UserComment, two-image Ultra HDR MPF |
| `honor` | HONOR / MagicOS | `IMG_YYYYMMDD_HHMMSS` | `experimental` | Static Ultra HDR, an MP4, and a 60-byte `v2` LIVE footer. Audio and OS builds differ by phone |

`standard`, `calibrated`, and `experimental` are the words `ap2a profiles` prints. HONOR stays experimental.

Profiles are Python classes, or third-party plugins via entry points. Xiaomi HyperOS, vivo OriginOS, and Samsung One UI are not built-in profiles. See [CONTRIBUTING.md](CONTRIBUTING.md), [docs/format-and-fidelity.md](docs/format-and-fidelity.md), and [docs/compatibility.md](docs/compatibility.md).

## How it compares

Each project below covers a different slice of moving a library. The table is only that split. ap2a does not replace a downloader, and it does not cover every Android gallery.

| Project | Library and albums | HDR gain map to Ultra HDR | Live Photo profiles | Stream audit | Resume and a separate audit |
|---|---|---|---|---|---|
| `osxphotos` / `icloudpd` | Yes | No | No | No | Export only |
| `MotionPhoto2` / `Live2MotionPhotos` | No | No | Standard Android | Basic remux | No |
| `Apple-photo-to-UltraHDR-motion-photo` | No | Yes | Standard Android | Basic | No |
| `video-to-live-photo-honor` | No | No | HONOR v2 footer | No | No |
| `ap2a` | Yes (`Photos.sqlite`, folder, manifest) | Yes (Rec.709 to log2 gain, ISO 21496-1) | `standard`, `oppo`, `honor` (experimental), plus a plugin API | CICP color, PTS/DTS, and NAL hashes | Yes (`plan`, `run`, `audit`) |

## Honest limits

The output is a phone-compatible derivative, not an archival replacement.

- **Keep the Apple originals.** The `.HEIC` and `.MOV` pair stays the master copy. This does not promise a lossless trip back into Apple Photos.
- **No invented HDR.** Missing MakerNote 33/48 or `HDRGainMapHeadroom` stops the conversion. It does not guess a brightness or quietly fall back to SDR.
- **No silent iCloud downloads, and no thumbnail stand-ins.** Cloud placeholders (`SF_DATALESS`) and missing edited renders are reported as blockers.
- **A passed audit is not the phone accepting the file.** `ap2a audit` checks the container, hashes, EXIF, a `libultrahdr` decode, and the video stream. Before the real move, copy a small batch over USB or exFAT, not through a chat app, and play it in the phone's own gallery.

## Roadmap

Not built yet:

- [ ] Apple JPEG gain-map HDR (`APPLE_HDR_JPEG_UNSUPPORTED`)
- [ ] DNG / RAW embedded preview, or a reference development path
- [ ] Slow-motion, Loop, and Bounce Live Photos
- [ ] Community profiles for Xiaomi HyperOS, vivo OriginOS, and Samsung One UI

## License

MIT. See [LICENSE](LICENSE).

The Android robot is reproduced or modified from work created and shared by Google and used according to terms described in the Creative Commons 3.0 Attribution License.
