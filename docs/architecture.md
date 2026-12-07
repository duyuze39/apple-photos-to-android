# Architecture & Deterministic Batch Runner

`ap2a` separates planning, parallel conversion, and independent auditing into three isolated stages so large photo libraries can migrate without silently dropping assets, inventing HDR metadata, or mutating the source library.

## Directory Isolation

Three directory roots must remain strictly separate and free of symlinks:

- **Source (`--input`, `--library`, or `--manifest`)**: Treated strictly read-only. Never modified, renamed, or hard-linked to output.
- **Work (`--work`)**: Holds `plan.json`, `status.json`, `audit.json`, `source/Photos.sqlite` snapshot (if applicable), per-asset JSON results, and verified canonical media.
- **Delivery (`--output`)**: Contains only `DCIM/Camera/` and `Pictures/` (`Pictures/Screenshots/` plus sanitized user album directories).

## Command Pipeline

1. `ap2a doctor`: Validates Python packages (`numpy`, `Pillow`, `pillow-heif`) and external binaries (`exiftool >= 13.49`, `ultrahdr_app >= 2.0.0`, `ffmpeg`), recording exact versions and SHA-256 checksums.
2. `ap2a plan`: Snapshots `Photos.sqlite` (or scans a folder/manifest), pairs Live Photos via file-level `ContentIdentifier`, routes each asset, allocates collision-safe capture-time filenames, and writes a checksum-protected `plan.json` without emitting delivery media.
3. `ap2a run`: Executes ready jobs sequentially or in a bounded worker thread pool (`--workers`), stages outputs on the destination filesystem, runs structural + reference-decoder + metadata verification, atomically publishes byte copies (stripping macOS extended attributes), and checkpoints each result. Re-running `run` safely resumes interrupted jobs.
4. `ap2a status`: Reads execution counts from `results/` without trusting partial states.
5. `ap2a audit`: Independently re-reads the source catalog/snapshot, recomputes expected routes, names, and placements from scratch, hashes every canonical and delivered file, re-verifies media containers and video elementary streams, and reports `VALID_TRIAL`, `VALID_CATALOG`, or `FAILED`.

## Source Adapters

### Folder (`--input`)
Recursively inventories files, ignoring dotfiles, `.photoslibrary` bundles, and non-media `.json`/`.xmp`/`.plist`/`.txt`/`.md` sidecars. Pairs Live Photos strictly via file-level Apple/QuickTime `ContentIdentifier` (ignoring track-level `VideoKeys` identifiers). Bare folders have no album or screenshot metadata; standalone videos require an explicit manifest or Photos library for local timezone naming.

### Manifest (`--manifest`)
Explicit JSON catalog (`schema_version: 1`):

```json
{
  "schema_version": 1,
  "assets": [
    {
      "id": "asset-001",
      "path": "/abs/path/current_or_original.HEIC",
      "original": "/abs/path/original.HEIC",
      "video": "/abs/path/paired.MOV",
      "kind": "image",
      "capture_local": "2026:10:14 12:30:00",
      "albums": [{"id": "album-trip", "name": "Trip"}],
      "screenshot": false
    }
  ]
}
```

### macOS Photos Library (`--library`)
Uses SQLite's backup API over a read-only connection (including live WAL state) to snapshot `database/Photos.sqlite` into `--work`. Requires known `ZASSET`, `ZADDITIONALASSETATTRIBUTES`, `ZGENERICALBUM`, and `Z_*ASSETS` join tables; unknown macOS schemas stop explicitly with `PHOTOS_SCHEMA_UNSUPPORTED`.

## Implemented Media Routes & Explicit Blockers

| Source Asset | Runner Route | Output & Verification |
|---|---|---|
| Apple gain-map HDR HEIC/HEIF (+ optional Live MOV) | `hdr` | Ultra HDR JPEG + target motion envelope; probed with `ultrahdr_app` |
| SDR HEIC/HEIF/TIFF with supported color profile | `sdr_render` | Color-managed JPEG, normalized orientation, EXIF capture audit |
| SDR JPEG/HEIC Live Photo | `sdr_live` | Single-file SDR Motion Photo / HONOR v2 envelope; AAC audio |
| Standard JPEG/PNG/GIF/WebP (no separate video) | `copy_image` | Decode check + exact byte copy preserving existing private trailers |
| Standalone AVC/HEVC video | `video_remux` | MP4 remux (copy video, AAC audio), preserving CICP color & rotation |
| RAW/DNG, Apple HDR JPEG, unknown HDR HEIF, slow-mo/loop variants | Blocker | Structured error code; no invented rendering or silent SDR downgrade |

## Album Placement & Naming Policies

- `--album-mode albums-only` (default): Assets in non-Screenshots user albums appear only under `Pictures/<album>/` (preserving multi-album membership). Screenshots without another user album go to `Pictures/Screenshots/`. Remaining assets go to `DCIM/Camera/`.
- `--album-mode camera-and-albums`: Non-screenshot assets appear in `DCIM/Camera/` in addition to all `Pictures/<album>/` memberships.
- `--album-mode flat-camera`: All non-screenshots go to `DCIM/Camera/`; screenshots go to `Pictures/Screenshots/`.
- `--naming`: `profile` (target default), `compact` (`IMGYYYYMMDDHHMMSS`), or `underscored` (`IMG_YYYYMMDD_HHMMSS`). Standalone videos use `VID`. Same-second collisions receive deterministic `_01`, `_02` suffixes.
