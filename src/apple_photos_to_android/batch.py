"""Deterministic plan/run/status/audit engine with bounded parallel execution."""

from __future__ import annotations

import json
import os
import shutil
import tempfile
import threading
from collections import Counter, defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Literal

from .catalog import load_catalog, snapshot_library
from .media import build_media, classify, verify_media
from .profiles import NamingStyle, get_profile
from .workflow import (
    WorkflowError,
    check_pair,
    clean_component,
    digest,
    engine_hash,
    fail,
    local_file,
    metadata,
    object_hash,
    toolchain,
    values,
    write_json,
)

SCHEMA = 2
AlbumMode = Literal["albums-only", "camera-and-albums", "flat-camera"]
NamingOption = Literal["profile", "compact", "underscored"]


def album_map(rows: list[dict[str, Any]]) -> dict[str, str]:
    """Build a collision-free, deterministic mapping from album ID to sanitized folder name."""
    albums: dict[str, str] = {}
    for row in rows:
        for album in row.get("albums", []):
            if not isinstance(album, dict) or not album.get("id") or not album.get("name"):
                fail("CATALOG_INVALID", "albums require stable id and name")
            if album["name"].strip().casefold() == "screenshots":
                continue
            if album["id"] in albums and albums[album["id"]] != album["name"]:
                fail("CATALOG_INVALID", "album id has conflicting names")
            albums[album["id"]] = album["name"]

    grouped: dict[str, list[str]] = defaultdict(list)
    for ident, name in albums.items():
        grouped[clean_component(name).casefold()].append(ident)

    mapping: dict[str, str] = {}
    used = {"screenshots"}
    for ident in sorted(albums):
        component = clean_component(albums[ident])
        key = component.casefold()
        if len(grouped[key]) > 1 or key in used:
            component += "__" + object_hash(ident)[:10]
        while component.casefold() in used:
            component += "_" + object_hash(ident)[:6]
        used.add(component.casefold())
        mapping[ident] = component
    return mapping


def placements(
    row: dict[str, Any],
    filename: str,
    mapping: dict[str, str],
    album_mode: AlbumMode = "albums-only",
) -> list[str]:
    """Compute delivery destination paths for an asset under the chosen album policy."""
    if album_mode == "flat-camera":
        folder = "Pictures/Screenshots/" if row.get("screenshot") else "DCIM/Camera/"
        return [folder + filename]

    album_ids = sorted(
        {a["id"] for a in row.get("albums", []) if a["name"].strip().casefold() != "screenshots"}
    )
    album_paths = [f"Pictures/{mapping[a]}/{filename}" for a in album_ids]
    if album_mode == "camera-and-albums":
        result = list(album_paths)
        if not row.get("screenshot"):
            result.insert(0, f"DCIM/Camera/{filename}")
        elif not album_paths:
            result.append(f"Pictures/Screenshots/{filename}")
        return result

    # Default: "albums-only"
    if album_paths:
        return album_paths
    fallback = "Pictures/Screenshots/" if row.get("screenshot") else "DCIM/Camera/"
    return [fallback + filename]


def source_hashes(row: dict[str, Any]) -> dict[str, str]:
    """Hash all local input files referenced by an asset record."""
    result: dict[str, str] = {}
    for key in ("path", "original", "video", "original_video"):
        if row.get(key):
            p = local_file(row[key])
            result[str(p.resolve())] = digest(p)
    return result


def capture_time(row: dict[str, Any], tools: dict[str, Any]) -> str:
    """Resolve local wall-clock capture timestamp formatted as YYYYMMDDHHMMSS."""
    # MOV timestamps are normally UTC; never name videos from bare QuickTime wall-clock values.
    if row["kind"] != "video":
        meta = metadata(row.get("original", row["path"]), tools["exiftool"])
        for tag in ("DateTimeOriginal", "CreateDate"):
            for raw in values(meta, tag):
                try:
                    return datetime.strptime(str(raw)[:19], "%Y:%m:%d %H:%M:%S").strftime(
                        "%Y%m%d%H%M%S"
                    )
                except ValueError:
                    pass
    raw = row.get("capture_local")
    if not raw:
        fail(
            "CAPTURE_TIME_MISSING",
            "provide local capture time with known timezone; do not use file mtime",
        )
    try:
        return datetime.strptime(str(raw), "%Y:%m:%d %H:%M:%S").strftime("%Y%m%d%H%M%S")
    except ValueError:
        fail("CAPTURE_TIME_INVALID", str(raw))


def make_jobs(
    rows: list[dict[str, Any]],
    tools: dict[str, Any],
    target: str,
    *,
    album_mode: AlbumMode = "albums-only",
    naming: NamingOption = "profile",
) -> tuple[list[dict[str, Any]], dict[str, str]]:
    """Classify routes, assign collision-safe filenames, and compute placements."""
    profile = get_profile(target)
    naming_style: NamingStyle | None = None if naming == "profile" else naming
    mapping = album_map(rows)
    jobs: list[dict[str, Any]] = []

    for row in sorted(rows, key=lambda r: str(r["id"])):
        job: dict[str, Any] = {"id": str(row["id"]), "asset": row, "status": "ready"}
        try:
            if row.get("blocker"):
                fail(
                    str(row["blocker"]),
                    "source adapter could not select a complete supported resource",
                )
            for key in ("path", "original", "video", "original_video"):
                if row.get(key):
                    local_file(row[key])
            if row.get("video"):
                job["content_identifier"] = check_pair(row["path"], row["video"], tools["exiftool"])
            route = classify(row, tools)
            job["route"] = route
            stamp = capture_time(row, tools)
            if route == "copy_image":
                ext = Path(row["path"]).suffix.lower()
            elif route == "video_remux":
                ext = ".mp4"
            else:
                ext = ".jpg"
            if ext == ".jpeg":
                ext = ".jpg"
            prefix = "VID" if row["kind"] == "video" else "IMG"
            job["base"] = profile.format_basename(prefix, stamp, style=naming_style)
            job["extension"] = ext
            job["input_hashes"] = source_hashes(row)
        except (WorkflowError, OSError, ValueError) as exc:
            job.update(
                status="blocked",
                error_code=getattr(exc, "code", "SOURCE_ERROR"),
                error=str(exc),
            )
        jobs.append(job)

    groups: dict[tuple[str, str], list[dict[str, Any]]] = defaultdict(list)
    for j in jobs:
        if j["status"] == "ready":
            groups[(j["base"], j["extension"])].append(j)

    used: set[str] = set()
    for group in groups.values():
        for idx, j in enumerate(sorted(group, key=lambda item: item["id"])):
            name = j["base"] + (f"_{idx:02d}" if idx else "") + j["extension"]
            if name.casefold() in used:
                fail("NAME_COLLISION", "unresolved output name collision")
            used.add(name.casefold())
            j["filename"] = name
            j["destinations"] = placements(j["asset"], name, mapping, album_mode=album_mode)
            j["job_hash"] = object_hash(
                {
                    k: j[k]
                    for k in ("id", "asset", "route", "filename", "destinations", "input_hashes")
                }
            )
    return jobs, mapping


def validate_roots(source: dict[str, Any], work: str | Path, output: str | Path) -> None:
    """Resolve symlinks and verify source, work, and output trees are strictly disjoint."""
    work_res = Path(work).resolve()
    out_res = Path(output).resolve()
    if work_res.is_relative_to(out_res) or out_res.is_relative_to(work_res):
        fail("UNSAFE_PATH", "work and output must be separate, non-nested directories")

    if source["kind"] == "library":
        src_res = Path(source["library"]).resolve()
    elif source["kind"] == "folder":
        src_res = Path(source["root"]).resolve()
    else:
        src_res = Path(source["path"]).resolve().parent

    for root in (work_res, out_res):
        if any(parent.suffix == ".photoslibrary" for parent in (root, *root.parents)):
            fail("UNSAFE_PATH", "work/output must not be inside a Photos library")
        if root.is_relative_to(src_res) or src_res.is_relative_to(root):
            fail("UNSAFE_PATH", "source/work/output overlap")


def load_plan(work: str | Path) -> dict[str, Any]:
    """Load and verify plan.json integrity, schema version, engine hash, and root paths."""
    work_dir = Path(work).resolve()
    plan_path = work_dir / "plan.json"
    doc = json.loads(plan_path.read_text(encoding="utf-8"))
    saved = doc.pop("plan_hash", None)
    if saved != object_hash(doc):
        fail("PLAN_CHANGED", "plan checksum mismatch; generate a new plan")
    doc["plan_hash"] = saved
    if doc.get("schema_version") != SCHEMA:
        fail("PLAN_VERSION_UNSUPPORTED", "plan version mismatch")
    if doc["engine_hash"] != engine_hash():
        fail("ENGINE_CHANGED", "package source changed; replan using a fresh work directory")
    validate_roots(doc["source"], doc["work"], doc["output"])
    if Path(doc["output"]).resolve() != Path(doc["output"]):
        fail("UNSAFE_PATH", "delivery root was redirected by a symlink")
    if Path(doc["work"]) != work_dir:
        fail("WORK_CHANGED", "plan work path mismatch")
    return doc


def summarize(doc: dict[str, Any], work: Path) -> dict[str, Any]:
    """Compute aggregate job counts and next recommended step."""
    counts: Counter[str] = Counter()
    errors: Counter[str] = Counter()
    for j in doc["jobs"]:
        if j["status"] == "blocked":
            counts["blocked"] += 1
            errors[j["error_code"]] += 1
            continue
        p = work / "results" / (object_hash(j["id"]) + ".json")
        if p.exists():
            r = json.loads(p.read_text(encoding="utf-8"))
            state = r.get("status", "pending")
            counts[state] += 1
            if r.get("error_code"):
                errors[r["error_code"]] += 1
        else:
            counts["pending"] += 1

    ready_for_audit = (
        counts.get("pending", 0) == 0
        and counts.get("failed", 0) == 0
        and counts.get("blocked", 0) == 0
    )
    return {
        "scope": "trial" if doc.get("trial") else "full_catalog",
        "target": doc["target"],
        "options": doc.get("options", {"album_mode": "albums-only", "naming": "profile"}),
        "catalog_assets": doc["catalog_assets"],
        "selected_assets": len(doc["jobs"]),
        "counts": dict(counts),
        "errors": dict(errors),
        "output": doc["output"],
        "work": str(work),
        "next_action": "audit" if ready_for_audit else "resolve_blockers_or_run",
        "device_acceptance": "separate_from_file_validation",
    }


def plan_batch(
    *,
    work: Path,
    output: Path,
    target: str,
    input_dir: Path | None = None,
    library: Path | None = None,
    manifest: Path | None = None,
    limit: int | None = None,
    album_mode: AlbumMode = "albums-only",
    naming: NamingOption = "profile",
    config: Path | None = None,
) -> dict[str, Any]:
    """Inventory sources, resolve routes/names/placements, and write plan.json."""
    get_profile(target)
    work_dir = work.resolve()
    output_dir = output.resolve()
    if work_dir.exists() and any(work_dir.iterdir()):
        fail("WORK_EXISTS", "planning needs a new empty work directory")
    if output_dir.exists() and any(output_dir.iterdir()):
        fail("OUTPUT_EXISTS", "planning requires an empty destination")

    if library is not None:
        source: dict[str, Any] = {"kind": "library", "library": str(library.resolve())}
    elif input_dir is not None:
        source = {"kind": "folder", "root": str(input_dir.resolve())}
    elif manifest is not None:
        source = {
            "kind": "manifest",
            "path": str(manifest.resolve()),
            "sha256": digest(manifest),
        }
    else:
        fail("SOURCE_MISSING", "one of input_dir, library, or manifest is required")

    validate_roots(source, work_dir, output_dir)
    work_dir.mkdir(parents=True, exist_ok=True)
    tools = toolchain(config)
    if library is not None:
        source = snapshot_library(library, work_dir / "source/Photos.sqlite")

    rows = load_catalog(source, tools)
    total = len(rows)
    if limit is not None:
        if limit < 1:
            fail("LIMIT_INVALID", "limit must be positive")
        rows = rows[:limit]
        source["selected_ids"] = [r["id"] for r in rows]

    jobs, mapping = make_jobs(rows, tools, target, album_mode=album_mode, naming=naming)
    for row in rows:
        for key in ("path", "original", "video", "original_video"):
            if row.get(key):
                p = Path(row[key]).resolve()
                if p.is_relative_to(work_dir) or p.is_relative_to(output_dir):
                    fail("UNSAFE_PATH", "source asset is in work/output")

    doc: dict[str, Any] = {
        "schema_version": SCHEMA,
        "created_utc": datetime.now(timezone.utc).isoformat(),
        "source": source,
        "work": str(work_dir),
        "output": str(output_dir),
        "target": target,
        "options": {"album_mode": album_mode, "naming": naming},
        "engine_hash": engine_hash(),
        "tools": tools,
        "catalog_assets": total,
        "trial": limit is not None,
        "album_map": mapping,
        "jobs": jobs,
    }
    doc["plan_hash"] = object_hash(doc)
    write_json(work_dir / "plan.json", doc)

    summary = summarize(doc, work_dir)
    summary["planned_placements"] = sum(len(j.get("destinations", [])) for j in jobs)
    summary["input_bytes"] = sum(
        Path(p).stat().st_size for p in {p for j in jobs for p in j.get("input_hashes", {})}
    )
    summary["space_note"] = (
        "Conservative estimate only: allow at least 3x input bytes for media, "
        "canonical files, and staging; output size varies."
    )
    write_json(work_dir / "status.json", summary)
    return summary


def check_inputs(job: dict[str, Any]) -> None:
    """Confirm all input files for a job still exist and match planned SHA-256 hashes."""
    for name, expected in job["input_hashes"].items():
        local_file(name)
        if digest(name) != expected:
            fail("SOURCE_CHANGED", name)


def publish_copy(source: str | Path, destination: str | Path) -> None:
    """Atomically publish a verified canonical file without copying extended attributes."""
    dest = Path(destination)
    if any(p.is_symlink() for p in (dest, *dest.parents)):
        fail("UNSAFE_PATH", "symlink in destination")
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists():
        if dest.is_file() and digest(dest) == digest(source):
            return
        fail("OUTPUT_CONFLICT", str(dest))

    fd, tmp = tempfile.mkstemp(prefix=".media-", dir=dest.parent)
    os.close(fd)
    try:
        # shutil.copyfile deliberately strips macOS xattrs so copying to exFAT/Android
        # does not synthesize AppleDouble ._* sidecars.
        shutil.copyfile(source, tmp)
        if digest(tmp) != digest(source):
            fail("COPY_CHANGED", "publication hash mismatch")
        try:
            os.link(tmp, dest)
        except FileExistsError:
            fail("OUTPUT_CONFLICT", str(dest))
        except OSError:
            with dest.open("xb") as f, open(tmp, "rb") as reader:
                shutil.copyfileobj(reader, f)
    finally:
        if Path(tmp).exists():
            Path(tmp).unlink()


def _execute_one_job(
    job: dict[str, Any],
    doc: dict[str, Any],
    work: Path,
    output: Path,
    tools: dict[str, Any],
) -> dict[str, Any]:
    result_path = work / "results" / (object_hash(job["id"]) + ".json")
    canonical = work / "canonical" / (object_hash(job["id"]) + job["extension"])
    result: dict[str, Any] = {
        "id": job["id"],
        "job_hash": job["job_hash"],
        "plan_hash": doc["plan_hash"],
        "status": "failed",
    }
    try:
        check_inputs(job)
        reusable = False
        if result_path.exists() and canonical.exists():
            old = json.loads(result_path.read_text(encoding="utf-8"))
            reusable = (
                old.get("status") == "complete"
                and old.get("job_hash") == job["job_hash"]
                and old.get("plan_hash") == doc["plan_hash"]
                and old.get("sha256") == digest(canonical)
            )
        if not reusable:
            with tempfile.TemporaryDirectory(prefix="convert-", dir=work) as temp:
                staged = Path(temp) / ("asset" + job["extension"])
                build_media(job, staged, tools, doc["target"])
                os.replace(staged, canonical)
        else:
            verify_media(job, canonical, tools, doc["target"])
        check_inputs(job)
        for rel in job["destinations"]:
            publish_copy(canonical, output / rel)
        result.update(
            status="complete",
            sha256=digest(canonical),
            bytes=canonical.stat().st_size,
            canonical=str(canonical),
            destinations=job["destinations"],
            reused=reusable,
        )
    except Exception as exc:
        result.update(
            error_code=getattr(exc, "code", "CONVERSION_FAILED"),
            error=str(exc)[-2000:],
        )
    write_json(result_path, result)
    return result


def run_batch(
    work: Path,
    config: Path | None = None,
    workers: int = 1,
    *,
    quiet: bool = False,
) -> dict[str, Any]:
    """Execute or resume a planned batch using 1 or more worker threads."""
    if workers < 0:
        fail("WORKERS_INVALID", "workers must be >= 0")
    worker_count = min(4, os.cpu_count() or 1) if workers == 0 else workers

    doc = load_plan(work)
    work_dir = Path(doc["work"])
    output_dir = Path(doc["output"])
    tools = doc["tools"]
    get_profile(doc["target"])

    now = toolchain(config or doc["tools"])
    if now != tools:
        fail("TOOLCHAIN_CHANGED", "resolved dependencies differ from plan")
    if output_dir.exists() and any(p.is_symlink() for p in output_dir.rglob("*")):
        fail("UNSAFE_PATH", "symlink in delivery tree")

    lock = work_dir / "run.lock"
    try:
        fd = os.open(lock, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        fail(
            "RUN_LOCKED",
            "another run or an interrupted run owns run.lock; inspect recorded PID before removing",
        )
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(str(os.getpid()))

    state_lock = threading.Lock()
    try:
        (output_dir / "DCIM/Camera").mkdir(parents=True, exist_ok=True)
        (output_dir / "Pictures/Screenshots").mkdir(parents=True, exist_ok=True)
        (work_dir / "results").mkdir(parents=True, exist_ok=True)
        (work_dir / "canonical").mkdir(parents=True, exist_ok=True)

        ready_jobs = [j for j in doc["jobs"] if j["status"] != "blocked"]

        def record_progress(job_id: str, result: dict[str, Any]) -> None:
            with state_lock:
                if not quiet:
                    print(
                        json.dumps(
                            {
                                "asset": job_id,
                                "status": result["status"],
                                "error_code": result.get("error_code"),
                                "reused": result.get("reused", False),
                            },
                            ensure_ascii=False,
                        ),
                        flush=True,
                    )
                write_json(work_dir / "status.json", summarize(doc, work_dir))

        if worker_count == 1 or len(ready_jobs) <= 1:
            for j in ready_jobs:
                res = _execute_one_job(j, doc, work_dir, output_dir, tools)
                record_progress(j["id"], res)
        else:
            with ThreadPoolExecutor(max_workers=worker_count) as pool:
                future_map = {
                    pool.submit(_execute_one_job, j, doc, work_dir, output_dir, tools): j["id"]
                    for j in ready_jobs
                }
                for future in as_completed(future_map):
                    job_id = future_map[future]
                    res = future.result()
                    record_progress(job_id, res)
    finally:
        if lock.exists():
            lock.unlink()

    summary = summarize(doc, work_dir)
    summary["workers"] = worker_count
    write_json(work_dir / "status.json", summary)
    return summary


def status_batch(work: Path) -> dict[str, Any]:
    """Read current batch execution counts without mutating state."""
    return summarize(load_plan(work), work.resolve())


def audit_batch(work: Path) -> dict[str, Any]:
    """Independently reconstruct expected catalog, names, placements, and verify all media."""
    doc = load_plan(work)
    tools = doc["tools"]
    work_dir = Path(doc["work"])
    output_dir = Path(doc["output"])
    if toolchain(doc["tools"]) != tools:
        fail("TOOLCHAIN_CHANGED", "audit toolchain differs from plan")

    options = doc.get("options", {"album_mode": "albums-only", "naming": "profile"})
    album_mode: AlbumMode = options.get("album_mode", "albums-only")
    naming: NamingOption = options.get("naming", "profile")

    rows = load_catalog(doc["source"], tools)
    fresh, mapping = make_jobs(rows, tools, doc["target"], album_mode=album_mode, naming=naming)
    errors: list[str] = []

    old = {j["id"]: j for j in doc["jobs"]}
    new = {j["id"]: j for j in fresh}
    if set(old) != set(new):
        errors.append("source asset set differs from plan")
    for ident, j in new.items():
        if ident not in old or j != old[ident]:
            errors.append(f"source metadata/selection/placement differs: {ident}")

    expected: set[str] = set()
    placements_count = 0
    complete = 0
    for j in fresh:
        if j["status"] != "ready":
            errors.append(f"{j.get('error_code', 'blocked')}: {j['id']}")
            continue

        # Independent placement oracle: derive expected paths directly from source metadata.
        if album_mode == "flat-camera":
            destinations = {
                ("Pictures/Screenshots/" if j["asset"].get("screenshot") else "DCIM/Camera/")
                + j["filename"]
            }
        else:
            names = [
                mapping[a["id"]]
                for a in j["asset"].get("albums", [])
                if a["name"].strip().casefold() != "screenshots"
            ]
            if album_mode == "camera-and-albums":
                destinations = {str(Path("Pictures") / name / j["filename"]) for name in names}
                if not j["asset"].get("screenshot"):
                    destinations.add("DCIM/Camera/" + j["filename"])
                elif not names:
                    destinations.add("Pictures/Screenshots/" + j["filename"])
            elif names:
                destinations = {str(Path("Pictures") / name / j["filename"]) for name in names}
            elif j["asset"].get("screenshot"):
                destinations = {"Pictures/Screenshots/" + j["filename"]}
            else:
                destinations = {"DCIM/Camera/" + j["filename"]}

        expected.update(destinations)
        placements_count += len(destinations)
        rp = work_dir / "results" / (object_hash(j["id"]) + ".json")
        try:
            result = json.loads(rp.read_text(encoding="utf-8"))
            if (
                result.get("status") != "complete"
                or result.get("job_hash") != j["job_hash"]
                or result.get("plan_hash") != doc["plan_hash"]
            ):
                fail("RESULT_INCOMPLETE", j["id"])
            if set(result["destinations"]) != destinations:
                fail("PLACEMENT_INVALID", j["id"])
            canonical = Path(result["canonical"]).resolve()
            canonical_root = (work_dir / "canonical").resolve()
            if not canonical.is_relative_to(canonical_root):
                fail("UNSAFE_PATH", "canonical result path is outside work area")
            if digest(canonical) != result["sha256"]:
                fail("CANONICAL_CHANGED", j["id"])
            verify_media(j, canonical, tools, doc["target"])
            check_inputs(j)
            for rel in destinations:
                p = output_dir / rel
                if (
                    p.is_symlink()
                    or digest(p) != result["sha256"]
                    or p.stat().st_size != result["bytes"]
                ):
                    fail("OUTPUT_CHANGED", rel)
                src_stat = Path(j["asset"]["path"]).stat()
                out_stat = p.stat()
                if out_stat.st_ino == src_stat.st_ino and out_stat.st_dev == src_stat.st_dev:
                    fail("SOURCE_HARDLINK", rel)
                if hasattr(os, "listxattr") and os.listxattr(p):  # type: ignore[attr-defined]
                    fail("OUTPUT_XATTR", rel)
            complete += 1
        except Exception as exc:
            errors.append(f"{getattr(exc, 'code', 'AUDIT_FAILED')}: {exc}")

    actual: set[str] = set()
    if output_dir.exists():
        if {p.name for p in output_dir.iterdir()} != {"DCIM", "Pictures"}:
            errors.append("delivery root must contain exactly DCIM and Pictures")
        dcim = output_dir / "DCIM"
        if dcim.exists() and {p.name for p in dcim.iterdir()} != {"Camera"}:
            errors.append("DCIM must contain only Camera")
        for p in output_dir.rglob("*"):
            if p.is_symlink():
                errors.append(f"symlink in delivery tree: {p}")
            if p.is_file():
                actual.add(str(p.relative_to(output_dir)))
    if actual != expected:
        missing = len(expected - actual)
        extra = len(actual - expected)
        errors.append(f"destination mismatch: {missing} missing, {extra} extra")

    status = (
        "VALID_TRIAL"
        if doc["trial"] and not errors
        else ("VALID_CATALOG" if not errors else "FAILED")
    )
    report = {
        "status": status,
        "scope": "trial" if doc["trial"] else "full_catalog",
        "target": doc["target"],
        "options": options,
        "catalog_assets": doc["catalog_assets"],
        "expected_assets": len(fresh),
        "completed_assets": complete,
        "expected_placements": placements_count,
        "actual_files": len(actual),
        "errors": errors,
        "device_acceptance": "required separately; not established by this audit",
    }
    write_json(work_dir / "audit.json", report)
    return report
