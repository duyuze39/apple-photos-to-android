"""Allow `python -m apple_photos_to_android` execution."""

from __future__ import annotations

from .cli import main

if __name__ == "__main__":
    raise SystemExit(main())
