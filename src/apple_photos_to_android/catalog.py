"""Read-only source catalog adapters for Photos.sqlite, local folders, and manifests."""

from __future__ import annotations

import json
import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from .workflow import (
    WorkflowError,
    content_id,
    digest,
    fail,
    local_file,
    metadata,
)

IMAGE_EXT = {
    ".heic",
    ".heif",
    ".jpg",
    ".jpeg",
    ".png",
    ".gif",
    ".webp",
    ".tif",
    ".tiff",
    ".dng",
    ".arw",
    ".cr2",
    ".cr3",
    ".nef",
}
VIDEO_EXT = {".mov", ".mp4", ".m4v", ".avi", ".mts"}


def snapshot_library(library: str | Path, destination: str | Path) -> dict[str, Any]:
    """Create a read-only SQLite backup (including live WAL state) of Photos.sqlite."""
    lib = Path(library).resolve()
    source = lib / "database/Photos.sqlite"
    local_file(source)
    dest = Path(destination)
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        fail("WORK_EXISTS", "snapshot already exists; use a new work directory")
    src_conn = sqlite3.connect(source.as_uri() + "?mode=ro", uri=True)
    dst_conn = sqlite3.connect(dest)
    try:
        src_conn.backup(dst_conn)
    finally:
        dst_conn.close()
        src_conn.close()
    return {
        "kind": "library",
        "library": str(lib),
        "snapshot": str(dest.resolve()),
        "snapshot_sha256": digest(dest),
    }


def _library_catalog(source: dict[str, Any]) -> list[dict[str, Any]]:
    lib = Path(source["library"])
    snap = Path(source["snapshot"])
    if digest(snap) != source["snapshot_sha256"]:
        fail("SOURCE_CHANGED", "Photos snapshot changed")
    conn = sqlite3.connect(snap.as_uri() + "?mode=ro", uri=True)
    conn.row_factory = sqlite3.Row
    try:
        tables = {r[0] for r in conn.execute("select name from sqlite_master where type='table'")}

        def columns(table_name: str) -> set[str]:
            return {r[1] for r in conn.execute(f'pragma table_info("{table_name}")')}

        required = {
            "ZASSET": {
                "Z_PK",
                "ZUUID",
                "ZKIND",
                "ZKINDSUBTYPE",
                "ZTRASHEDSTATE",
                "ZHIDDEN",
                "ZISDETECTEDSCREENSHOT",
                "ZDIRECTORY",
                "ZFILENAME",
                "ZDATECREATED",
                "ZADJUSTMENTSSTATE",
                "ZADDITIONALATTRIBUTES",
            },
            "ZADDITIONALASSETATTRIBUTES": {
                "Z_PK",
                "ZTIMEZONEOFFSET",
                "ZINFERREDTIMEZONEOFFSET",
            },
            "ZGENERICALBUM": {"Z_PK", "ZUUID", "ZTITLE", "ZKIND", "ZTRASHEDSTATE"},
        }
        for table_name, cols in required.items():
            if table_name not in tables or not cols <= columns(table_name):
                fail("PHOTOS_SCHEMA_UNSUPPORTED", f"missing required {table_name} columns")

        joins: list[tuple[str, str, str]] = []
        for table_name in tables:
            if re.fullmatch(r"Z_\d+ASSETS", table_name):
                cols = columns(table_name)
                album_cols = [c for c in cols if re.fullmatch(r"Z_\d+ALBUMS", c)]
                asset_cols = [c for c in cols if re.fullmatch(r"Z_\d+ASSETS", c)]
                if len(album_cols) == 1 and len(asset_cols) == 1:
                    joins.append((table_name, album_cols[0], asset_cols[0]))
        if len(joins) != 1:
            fail("PHOTOS_SCHEMA_UNSUPPORTED", "cannot resolve unique album membership table")
        jt, ac, ic = joins[0]

        members: dict[int, list[dict[str, str]]] = {}
        album_query = (
            f'SELECT j."{ic}" asset, b.ZUUID uuid, b.ZTITLE title '
            f'FROM "{jt}" j JOIN ZGENERICALBUM b ON b.Z_PK = j."{ac}" '
            "WHERE b.ZKIND = 2 AND b.ZTRASHEDSTATE = 0"
        )
        for row in conn.execute(album_query):
            if not row["uuid"] or not row["title"]:
                fail("PHOTOS_SCHEMA_UNSUPPORTED", "regular album missing identity/title")
            members.setdefault(row["asset"], []).append({"id": row["uuid"], "name": row["title"]})

        result: list[dict[str, Any]] = []
        asset_query = (
            "SELECT a.*, x.ZTIMEZONEOFFSET tz, x.ZINFERREDTIMEZONEOFFSET inferred_tz "
            "FROM ZASSET a "
            "LEFT JOIN ZADDITIONALASSETATTRIBUTES x ON x.Z_PK = a.ZADDITIONALATTRIBUTES "
            "WHERE a.ZTRASHEDSTATE = 0 "
            "ORDER BY a.ZDATECREATED DESC, a.ZUUID"
        )
        for row in conn.execute(asset_query):
            if not row["ZUUID"] or row["ZKIND"] not in (0, 1):
                fail("PHOTOS_SCHEMA_UNSUPPORTED", "unknown eligible asset identity/kind")
            uid = row["ZUUID"]
            directory = row["ZDIRECTORY"]
            filename = row["ZFILENAME"]
            block: str | None = None
            if not filename or directory is None:
                fail("PHOTOS_SCHEMA_UNSUPPORTED", "missing original resource recipe")
            original = (lib / "originals" / directory / filename).resolve()
            if not original.is_relative_to(lib.resolve()):
                fail("PHOTOS_SCHEMA_UNSUPPORTED", "referenced/external original unsupported")

            is_video = row["ZKIND"] == 1
            live = not is_video and bool(row["ZKINDSUBTYPE"] & 2)
            render_dir = lib / "resources/renders" / uid[0]
            recipe = uid + ("_2_0_a." if is_video else "_1_201_a.")
            renders = [
                p
                for p in render_dir.glob(recipe + "*")
                if p.suffix.lower() in IMAGE_EXT | VIDEO_EXT
            ]
            if len(renders) > 1:
                fail("PHOTOS_RENDER_AMBIGUOUS", uid)
            current = renders[0] if renders else None
            selected = current if current else original
            if row["ZADJUSTMENTSSTATE"] and not current:
                block = "EDITED_RENDER_MISSING"

            video: Path | None = None
            original_video: Path | None = None
            if live:
                original_video = original.with_name(original.stem + "_3.mov")
                motions = list(render_dir.glob(uid + "_2_100_a.mov"))
                if current and not motions:
                    block = "EDITED_MOTION_MISSING"
                video = motions[0] if current and motions else original_video
            if is_video and row["ZKINDSUBTYPE"] != 0:
                block = "SPECIAL_VIDEO_UNSUPPORTED"

            tz = row["tz"] if row["tz"] is not None else row["inferred_tz"]
            capture: str | None = None
            if tz is not None and row["ZDATECREATED"] is not None:
                capture = (
                    datetime(2001, 1, 1) + timedelta(seconds=row["ZDATECREATED"] + tz)
                ).strftime("%Y:%m:%d %H:%M:%S")

            result.append(
                {
                    "id": uid,
                    "path": str(selected),
                    "original": str(original),
                    "video": str(video) if video else None,
                    "original_video": str(original_video) if original_video else None,
                    "albums": members.get(row["Z_PK"], []),
                    "screenshot": bool(row["ZISDETECTEDSCREENSHOT"]),
                    "hidden": bool(row["ZHIDDEN"]),
                    "capture_local": capture,
                    "timezone_offset_seconds": tz,
                    "edited": bool(current),
                    "blocker": block,
                    "kind": "video" if is_video else "image",
                }
            )
        return result
    finally:
        conn.close()


def _folder_catalog(source: dict[str, Any], tools: dict[str, Any]) -> list[dict[str, Any]]:
    root = Path(source["root"])
    files: list[Path] = []
    for p in root.rglob("*"):
        if any(part.startswith(".") for part in p.relative_to(root).parts) or any(
            part.endswith(".photoslibrary") for part in p.parts
        ):
            continue
        if p.is_file() and p.suffix.lower() not in {".json", ".xmp", ".plist", ".txt", ".md"}:
            files.append(p.resolve())
    files.sort()

    meta: dict[Path, dict[str, Any]] = {}
    errors: dict[Path, str] = {}
    for p in files:
        try:
            local_file(p)
            meta[p] = metadata(p, tools["exiftool"])
        except WorkflowError as exc:
            errors[p] = exc.code

    image_ids: dict[str, list[Path]] = {}
    video_ids: dict[str, list[Path]] = {}
    for p, m in meta.items():
        try:
            ident = content_id(m)
        except WorkflowError:
            continue
        target_map = image_ids if p.suffix.lower() in IMAGE_EXT else video_ids
        target_map.setdefault(ident, []).append(p)

    claimed: set[Path] = set()
    result: list[dict[str, Any]] = []
    for p in files:
        if p.suffix.lower() in VIDEO_EXT:
            continue
        video: Path | None = None
        block = errors.get(p)
        try:
            ident = content_id(meta.get(p, {}))
            matches = video_ids.get(ident, [])
            if len(image_ids[ident]) != 1 or len(matches) > 1:
                block = "PAIR_AMBIGUOUS"
                claimed.update(matches)
            elif matches:
                video = matches[0]
                claimed.add(video)
            else:
                block = "PAIRED_VIDEO_MISSING"
        except WorkflowError as exc:
            if exc.code != "PAIR_IDENTIFIER_MISSING":
                block = exc.code
        result.append(
            {
                "id": str(p.relative_to(root)),
                "path": str(p),
                "original": str(p),
                "video": str(video) if video else None,
                "albums": [],
                "screenshot": False,
                "kind": "image",
                "blocker": block,
            }
        )

    for p in files:
        if p.suffix.lower() in VIDEO_EXT and p not in claimed:
            block = errors.get(p)
            try:
                content_id(meta.get(p, {}))
                block = "ORPHAN_MOTION_VIDEO"
            except WorkflowError as exc:
                if exc.code != "PAIR_IDENTIFIER_MISSING":
                    block = exc.code
            result.append(
                {
                    "id": str(p.relative_to(root)),
                    "path": str(p),
                    "original": str(p),
                    "video": None,
                    "albums": [],
                    "screenshot": False,
                    "kind": "video",
                    "blocker": block,
                }
            )
    return result


def load_catalog(source: dict[str, Any], tools: dict[str, Any]) -> list[dict[str, Any]]:
    """Load and validate an asset catalog from a library, folder, or JSON manifest."""
    kind = source["kind"]
    if kind == "library":
        rows = _library_catalog(source)
    elif kind == "folder":
        rows = _folder_catalog(source, tools)
    elif kind == "manifest":
        p = Path(source["path"])
        if digest(p) != source["sha256"]:
            fail("SOURCE_CHANGED", "input manifest changed")
        doc = json.loads(p.read_text(encoding="utf-8"))
        if doc.get("schema_version") != 1:
            fail("MANIFEST_INVALID", "schema_version must be 1")
        rows = doc["assets"]
        for row in rows:
            if not isinstance(row.get("screenshot"), bool) or not isinstance(
                row.get("albums"), list
            ):
                fail("MANIFEST_INVALID", "explicit screenshot boolean and album list required")
            row.setdefault("original", row["path"])
            row.setdefault(
                "kind",
                "video" if Path(row["path"]).suffix.lower() in VIDEO_EXT else "image",
            )
            for key in ("path", "original", "video"):
                if row.get(key) and not Path(row[key]).is_absolute():
                    fail("MANIFEST_INVALID", "source paths must be absolute")
    else:
        fail("SOURCE_UNSUPPORTED", str(kind))

    ids = [str(r["id"]) for r in rows]
    if len(ids) != len(set(ids)):
        fail("CATALOG_DUPLICATE", "asset ids are not unique")
    if source.get("selected_ids") is not None:
        selected = set(source["selected_ids"])
        if not selected <= set(ids):
            fail("SOURCE_CHANGED", "selected assets missing from source")
        rows = [r for r in rows if r["id"] in selected]
    return rows
