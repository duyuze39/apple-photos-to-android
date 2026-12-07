# Contributing

Thank you for helping improve `apple-photos-to-android` (`ap2a`)! We especially welcome **new Android OEM compatibility profiles** (such as Xiaomi HyperOS, vivo OriginOS, Samsung One UI, or Huawei HarmonyOS) and **real-device validation reports**.

## Development Setup

```bash
git clone https://github.com/duyuze39/apple-photos-to-android.git
cd apple-photos-to-android
uv sync --extra dev
# Or with standard venv/pip:
python3 -m venv .venv
.venv/bin/python -m pip install -e ".[dev]"
```

Run linting and tests:

```bash
ruff check src tests
ruff format --check src tests
pytest -v -m "not integration"
# With exiftool, ultrahdr_app >= 2.0.0, and ffmpeg installed:
pytest -v
```

## Adding a New Vendor Compatibility Profile

Vendor behaviors live under `src/apple_photos_to_android/profiles/`. You can add a built-in profile directly in the repository or publish an independent plugin package exposing the `apple_photos_to_android.profiles` entry-point group.

### Minimal Built-in Profile Template

Create `src/apple_photos_to_android/profiles/xiaomi.py`:

```python
"""Xiaomi / HyperOS Ultra HDR + Motion Photo compatibility profile."""

from __future__ import annotations

from pathlib import Path
from .standard import StandardProfile


class XiaomiProfile(StandardProfile):
    name = "xiaomi"
    display_name = "Xiaomi / HyperOS (Example)"
    status = "community"
    summary = "Example Xiaomi HyperOS profile preserving Ultra HDR and Motion Photo."
    naming_style = "underscored"
    requires_still_timestamp = True
    requires_mp4_video = False

    def prepare_base_jpeg(self, base_jpeg: Path, *, has_video: bool, exiftool: str) -> None:
        # Add vendor-specific APP/EXIF markers if needed before encoding.
        _ = (base_jpeg, has_video, exiftool)
```

Then register it in `src/apple_photos_to_android/profiles/__init__.py` inside `_register_builtins()`:

```python
from .xiaomi import XiaomiProfile
# add XiaomiProfile() to the registration tuple
```

### External Plugin Package (Optional)

A third-party package can register a `DeviceProfile` subclass without editing `ap2a` by declaring an entry point in its `pyproject.toml`:

```toml
[project.entry-points."apple_photos_to_android.profiles"]
xiaomi = "my_ap2a_xiaomi_plugin:XiaomiProfile"
```

### Requirements for New Profiles

1. **Preserve all container invariants**: never copy device-specific private calibration/watermark trailers or invalid MPF sizes from sample captures.
2. **Pass reference probing**: static Ultra HDR portions must pass `ultrahdr_app -m 1 -j ... -P` and `ap2a verify`.
3. **Add synthetic tests**: verify assembly, extraction, and corrupted-envelope rejection in `tests/test_profiles.py` without committing private user photos.
4. **Be honest about evidence**: clearly document phone model, OS/Gallery version, transfer method, and whether HDR, motion, and audio were independently verified.
