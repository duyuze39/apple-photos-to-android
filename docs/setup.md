# Installation & Toolchain Setup

`ap2a` requires Python 3.10+ along with three external CLI tools: **ExifTool >= 13.49**, **Google libultrahdr (`ultrahdr_app`) >= 2.0.0**, and **FFmpeg** (with an AAC encoder).

## Option A: Docker (Zero Local Build)

The provided `Dockerfile` bundles Python 3.12, ExifTool 13.59, FFmpeg, and `libultrahdr` v2.0.0 compiled from source:

```bash
docker build -t apple-photos-to-android:latest .
docker run --rm apple-photos-to-android:latest doctor
```

Docker works out of the box on macOS, Linux, and Windows (WSL2) for `--input` folders, `--manifest` catalogs, and single-file `convert`/`verify`. For direct macOS `--library` `.photoslibrary` SQLite snapshots, local macOS installation is recommended.

## Option B: Local Installation (macOS / Linux)

### 1. Install `ap2a`

```bash
# With uv (recommended)
uv tool install git+https://github.com/duyuze39/apple-photos-to-android.git
# Or from a local checkout
pipx install .
```

### 2. Install External Tools on macOS

```bash
brew install exiftool libultrahdr ffmpeg
```

Confirm versions (`exiftool >= 13.49`, `ultrahdr_app >= 2.0.0`):

```bash
exiftool -ver
ultrahdr_app
ffmpeg -version
```

### 3. Build `libultrahdr` v2.0.0+ from Source (Linux or Outdated Package Managers)

If your system package manager ships an older `libultrahdr`, build Google's official `v2.0.0` release:

```bash
git clone --depth 1 --branch v2.0.0 https://github.com/google/libultrahdr.git
cmake -G Ninja -S libultrahdr -B libultrahdr-build \
  -DCMAKE_BUILD_TYPE=Release \
  -DBUILD_SHARED_LIBS=OFF \
  -DUHDR_BUILD_DEPS=1 \
  -DUHDR_BUILD_TESTS=0 \
  -DUHDR_ENABLE_HEIF=OFF \
  -DUHDR_ENABLE_AVIF=OFF \
  -DUHDR_WRITE_XMP=ON \
  -DUHDR_WRITE_ISO=ON
cmake --build libultrahdr-build --target ultrahdr_app --parallel
```

## Tool Discovery & Overrides

`ap2a` resolves binaries in the following precedence order:

1. Explicit `--config tools.json` (or `--exiftool` / `--ultrahdr-app` / `--ffmpeg` on `convert` & `verify`):
   ```json
   {
     "exiftool": "/abs/path/to/exiftool",
     "ultrahdr_app": "/abs/path/to/ultrahdr_app",
     "ffmpeg": "/abs/path/to/ffmpeg"
   }
   ```
2. Environment variables: `EXIFTOOL`, `ULTRAHDR_APP`, `FFMPEG`
3. System `PATH`

Override the built-in CC0 Display P3 ICC profile at any time via `DISPLAY_P3_ICC=/abs/path/to/DisplayP3.icc` or `--display-p3-icc`.

Run `ap2a doctor` before every migration to verify your environment.
