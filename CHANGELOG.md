# Changelog

All notable changes to `apple-photos-to-android` (`ap2a`) are documented in this file.

## [0.1.0] - 2026-12-07

### Added
- Packaged the tool as a standard Python CLI (`ap2a` / `apple-photos-to-android`) alongside an agent-ready `SKILL.md`.
- Implemented a pluggable `DeviceProfile` registry (`ap2a profiles` + `apple_photos_to_android.profiles` entry-point support) with built-in `standard`, `oppo`, and `honor` profiles.
- Added bounded multi-threaded batch execution (`ap2a run --workers N`) with lock-protected progress updates and checkpoint resumption.
- Replaced the macOS-only system ICC path lookup with a self-contained, CC0-licensed pure-Python ICC v2.4.0 Display P3 generator (`color_profiles.py`) and optional `DISPLAY_P3_ICC` override.
- Added configurable album routing (`--album-mode albums-only|camera-and-albums|flat-camera`) and filename policies (`--naming profile|compact|underscored`).
- Added multi-stage `Dockerfile` (bundling Python 3.12, ExifTool 13.59, FFmpeg, and Google `libultrahdr` v2.0.0), `docker-compose.yml`, GitHub Actions CI, and synthetic pytest test suite.
