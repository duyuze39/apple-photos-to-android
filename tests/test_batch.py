"""Tests for routing, album/naming policies, collision safety, and parallel batching."""

from __future__ import annotations

import io
import sqlite3
from pathlib import Path

import pytest
from PIL import Image, ImageCms

from apple_photos_to_android.batch import (
    album_map,
    make_jobs,
    placements,
    publish_copy,
    validate_roots,
)
from apple_photos_to_android.catalog import load_catalog
from apple_photos_to_android.workflow import (
    WorkflowError,
    content_id,
    digest,
    engine_hash,
    write_json,
)


def test_screenshot_fallback_and_album_modes() -> None:
    trip = {"id": "trip", "name": "旅行"}
    shots = {"id": "system-like", "name": "Screenshots"}
    rows = [{"albums": [trip, shots], "screenshot": True}]
    mapping = album_map(rows)

    # albums-only (default)
    assert placements(rows[0], "x.jpg", mapping, "albums-only") == ["Pictures/旅行/x.jpg"]
    assert placements({"albums": [shots], "screenshot": True}, "x.jpg", mapping, "albums-only") == [
        "Pictures/Screenshots/x.jpg"
    ]
    assert placements({"albums": [], "screenshot": True}, "x.jpg", mapping, "albums-only") == [
        "Pictures/Screenshots/x.jpg"
    ]
    assert placements({"albums": [], "screenshot": False}, "x.jpg", mapping, "albums-only") == [
        "DCIM/Camera/x.jpg"
    ]

    # camera-and-albums
    non_shot_in_album = {"albums": [trip], "screenshot": False}
    assert placements(non_shot_in_album, "x.jpg", mapping, "camera-and-albums") == [
        "DCIM/Camera/x.jpg",
        "Pictures/旅行/x.jpg",
    ]
    assert placements(rows[0], "x.jpg", mapping, "camera-and-albums") == ["Pictures/旅行/x.jpg"]
    assert placements(
        {"albums": [], "screenshot": True}, "x.jpg", mapping, "camera-and-albums"
    ) == ["Pictures/Screenshots/x.jpg"]

    # flat-camera
    assert placements(non_shot_in_album, "x.jpg", mapping, "flat-camera") == ["DCIM/Camera/x.jpg"]
    assert placements(rows[0], "x.jpg", mapping, "flat-camera") == ["Pictures/Screenshots/x.jpg"]


def test_multiple_albums_without_camera() -> None:
    row = {"albums": [{"id": "a", "name": "A"}, {"id": "b", "name": "B"}], "screenshot": False}
    assert set(placements(row, "x.jpg", album_map([row]))) == {
        "Pictures/A/x.jpg",
        "Pictures/B/x.jpg",
    }


def test_album_sanitization_collisions() -> None:
    row = {
        "albums": [
            {"id": "a", "name": "a/b"},
            {"id": "b", "name": "a:b"},
            {"id": "c", "name": "Screenshots:"},
        ]
    }
    names = album_map([row])
    assert len({x.casefold() for x in names.values()}) == 3
    assert "Screenshots" not in names.values()
    assert all("/" not in x and ":" not in x for x in names.values())
    assert names == album_map([{"albums": list(reversed(row["albums"]))}])


def test_exclusive_publication(tmp_path: Path) -> None:
    root = tmp_path.resolve()
    src = root / "source"
    dst = root / "target"
    src.write_bytes(b"original")
    publish_copy(src, dst)
    assert dst.read_bytes() == b"original"
    publish_copy(src, dst)

    dst.write_bytes(b"foreign file")
    with pytest.raises(WorkflowError):
        publish_copy(src, dst)
    assert dst.read_bytes() == b"foreign file"


def test_work_source_overlap() -> None:
    with pytest.raises(WorkflowError):
        validate_roots({"kind": "folder", "root": "/tmp/source"}, "/tmp/source/work", "/tmp/out")
    with pytest.raises(WorkflowError):
        validate_roots({"kind": "folder", "root": "/tmp/source"}, "/tmp/work", "/tmp/work/out")


def test_identifier_validation() -> None:
    assert (
        content_id({"Apple:ContentIdentifier": "ABC", "MakerNotes:ContentIdentifier": "abc"})
        == "abc"
    )
    assert (
        content_id(
            {"Keys:ContentIdentifier": "ABC", "VideoKeys:ContentIdentifier": "different-track-id"}
        )
        == "abc"
    )
    with pytest.raises(WorkflowError):
        content_id({})
    with pytest.raises(WorkflowError):
        content_id({"A:ContentIdentifier": "abc", "B:ContentIdentifier": "def"})


def test_unknown_photos_schema_stops(tmp_path: Path) -> None:
    snap = tmp_path / "Photos.sqlite"
    conn = sqlite3.connect(snap)
    conn.execute("CREATE TABLE unrelated(id INTEGER)")
    conn.close()
    source = {
        "kind": "library",
        "library": str(tmp_path / "library.photoslibrary"),
        "snapshot": str(snap),
        "snapshot_sha256": digest(snap),
    }
    with pytest.raises(WorkflowError) as ctx:
        load_catalog(source, {})
    assert ctx.value.code == "PHOTOS_SCHEMA_UNSUPPORTED"


def test_manifest_rejects_duplicate_and_relative_sources(tmp_path: Path) -> None:
    manifest_path = tmp_path / "source.json"
    row = {"id": "a", "path": "/tmp/a.jpg", "albums": [], "screenshot": False}
    write_json(manifest_path, {"schema_version": 1, "assets": [row, row]})
    with pytest.raises(WorkflowError):
        load_catalog(
            {"kind": "manifest", "path": str(manifest_path), "sha256": digest(manifest_path)}, {}
        )

    row["path"] = "relative.jpg"
    write_json(manifest_path, {"schema_version": 1, "assets": [row]})
    with pytest.raises(WorkflowError):
        load_catalog(
            {"kind": "manifest", "path": str(manifest_path), "sha256": digest(manifest_path)}, {}
        )


def test_engine_hash_covers_subpackages() -> None:
    h = engine_hash()
    assert len(h) == 64


def test_make_jobs_naming_override(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    jpg = tmp_path / "sample.jpg"
    buf = io.BytesIO()
    icc = ImageCms.ImageCmsProfile(ImageCms.createProfile("sRGB")).tobytes()
    Image.new("RGB", (16, 16), (10, 20, 30)).save(buf, "JPEG", quality=90, icc_profile=icc)
    jpg.write_bytes(buf.getvalue())

    monkeypatch.setattr(
        "apple_photos_to_android.media.metadata",
        lambda path, exiftool: {},
    )
    monkeypatch.setattr(
        "apple_photos_to_android.batch.metadata",
        lambda path, exiftool: {"EXIF:DateTimeOriginal": "2026:10:14 08:09:10"},
    )

    rows = [
        {
            "id": "asset-1",
            "path": str(jpg),
            "original": str(jpg),
            "albums": [],
            "screenshot": False,
            "kind": "image",
        }
    ]
    tools = {"exiftool": "exiftool"}

    jobs_compact, _ = make_jobs(rows, tools, "standard", naming="compact")
    assert jobs_compact[0]["filename"] == "IMG20261014080910.jpg"

    jobs_under, _ = make_jobs(rows, tools, "oppo", naming="underscored")
    assert jobs_under[0]["filename"] == "IMG_20261014_080910.jpg"
