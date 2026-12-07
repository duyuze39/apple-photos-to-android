"""Pluggable device compatibility profile registry and interface."""

from __future__ import annotations

import importlib.metadata
from abc import ABC, abstractmethod
from pathlib import Path
from typing import Literal

ProfileStatus = Literal["standard", "calibrated", "experimental", "community"]
NamingStyle = Literal["underscored", "compact"]


class DeviceProfile(ABC):
    """Contract implemented by every Android target compatibility profile."""

    name: str
    display_name: str
    status: ProfileStatus
    summary: str
    naming_style: NamingStyle = "underscored"
    requires_still_timestamp: bool = False
    requires_mp4_video: bool = False

    def format_basename(self, prefix: str, stamp: str, style: NamingStyle | None = None) -> str:
        """Format a deterministic capture-time basename (e.g. IMG_20261014_123000)."""
        chosen = style or self.naming_style
        if chosen == "compact":
            return f"{prefix}{stamp}"
        return f"{prefix}_{stamp[:8]}_{stamp[8:]}"

    def prepare_base_jpeg(self, base_jpeg: Path, *, has_video: bool, exiftool: str) -> None:
        """Optionally patch the primary JPEG before Ultra HDR or SDR Motion assembly."""
        _ = (base_jpeg, has_video, exiftool)

    @abstractmethod
    def assemble_hdr_still(self, ultrahdr: bytes) -> bytes:
        """Normalize a static Ultra HDR JPEG container for this target."""

    @abstractmethod
    def assemble_hdr_motion(
        self,
        ultrahdr: bytes,
        video_path: Path,
        video_mime: str,
        presentation_timestamp_us: int,
        ffmpeg: str | None,
    ) -> bytes:
        """Combine an Ultra HDR JPEG and motion video for this target."""

    @abstractmethod
    def assemble_sdr_motion(
        self,
        primary_jpeg: bytes,
        video_path: Path,
        video_mime: str,
        presentation_timestamp_us: int,
        ffmpeg: str | None,
    ) -> bytes:
        """Combine an SDR JPEG and motion video for this target."""

    @abstractmethod
    def extract_motion_video(self, data: bytes, *, is_hdr: bool) -> bytes:
        """Validate motion envelope boundaries and extract embedded video bytes."""

    def verify_hdr_trailing(
        self, data: bytes, gain_end: int
    ) -> tuple[int, list[str], list[str]] | None:
        """Inspect non-GContainer trailing bytes after an Ultra HDR gain map.

        Return (video_bytes, errors, warnings) if this profile recognizes the
        envelope, or None if unrecognized.
        """
        _ = (data, gain_end)
        return None

    def verify_generated_output(self, path: Path, *, route: str, has_video: bool) -> None:
        """Run target-specific structural assertions on a generated output file."""
        _ = (path, route, has_video)

    def to_dict(self) -> dict[str, object]:
        """Serialize public profile metadata for CLI and JSON callers."""
        return {
            "name": self.name,
            "display_name": self.display_name,
            "status": self.status,
            "summary": self.summary,
            "naming_style": self.naming_style,
            "requires_still_timestamp": self.requires_still_timestamp,
            "requires_mp4_video": self.requires_mp4_video,
        }


class ProfileRegistry:
    """In-memory registry for built-in and entry-point device profiles."""

    def __init__(self) -> None:
        self._profiles: dict[str, DeviceProfile] = {}

    def register(self, profile: DeviceProfile, *, replace: bool = False) -> DeviceProfile:
        key = profile.name.strip().lower()
        if not key:
            raise ValueError("profile name must be non-empty")
        if key in self._profiles and not replace:
            raise ValueError(f"profile already registered: {key}")
        self._profiles[key] = profile
        return profile

    def unregister(self, name: str) -> None:
        self._profiles.pop(name.strip().lower(), None)

    def get(self, name: str) -> DeviceProfile:
        key = name.strip().lower()
        if key not in self._profiles:
            available = ", ".join(sorted(self._profiles))
            raise ValueError(f"unknown target profile {name!r}; available: {available}")
        return self._profiles[key]

    def list(self) -> tuple[DeviceProfile, ...]:
        return tuple(self._profiles.values())


_REGISTRY = ProfileRegistry()
_ENTRYPOINTS_LOADED = False


def register_profile(profile: DeviceProfile, *, replace: bool = False) -> DeviceProfile:
    """Register a DeviceProfile instance in the global registry."""
    return _REGISTRY.register(profile, replace=replace)


def unregister_profile(name: str) -> None:
    """Remove a registered profile by name (primarily for isolated tests)."""
    _REGISTRY.unregister(name)


def load_entrypoint_profiles() -> None:
    """Load third-party profiles exposed via `apple_photos_to_android.profiles`."""
    global _ENTRYPOINTS_LOADED
    if _ENTRYPOINTS_LOADED:
        return
    _ENTRYPOINTS_LOADED = True
    eps = importlib.metadata.entry_points(group="apple_photos_to_android.profiles")
    for ep in eps:
        loaded = ep.load()
        instance = loaded() if isinstance(loaded, type) else loaded
        if not isinstance(instance, DeviceProfile):
            raise TypeError(f"entry point {ep.name!r} did not yield a DeviceProfile")
        _REGISTRY.register(instance, replace=False)


def get_profile(name: str) -> DeviceProfile:
    """Resolve a target profile by name, loading entry-point plugins if needed."""
    load_entrypoint_profiles()
    return _REGISTRY.get(name)


def list_profiles() -> tuple[DeviceProfile, ...]:
    """Return all registered target profiles."""
    load_entrypoint_profiles()
    return _REGISTRY.list()


def _register_builtins() -> None:
    from .honor import HonorProfile
    from .oppo import OppoProfile
    from .standard import StandardProfile

    for profile in (StandardProfile(), OppoProfile(), HonorProfile()):
        register_profile(profile, replace=True)


_register_builtins()

__all__ = [
    "DeviceProfile",
    "NamingStyle",
    "ProfileRegistry",
    "ProfileStatus",
    "get_profile",
    "list_profiles",
    "load_entrypoint_profiles",
    "register_profile",
    "unregister_profile",
]
