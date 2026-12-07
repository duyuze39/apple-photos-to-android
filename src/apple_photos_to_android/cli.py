"""Unified CLI entry point (`ap2a`) for migration, conversion, and verification."""

from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

from . import __version__
from .batch import audit_batch, plan_batch, run_batch, status_batch
from .convert import ConversionError, bounded_quality, convert_file
from .profiles import list_profiles
from .verify import format_report_json, format_report_text, verify_file
from .workflow import engine_hash, toolchain


def build_parser() -> argparse.ArgumentParser:
    """Construct the top-level CLI parser with all subcommands."""
    profile_names = tuple(p.name for p in list_profiles())
    parser = argparse.ArgumentParser(
        prog="ap2a",
        description=(
            "Deterministic Apple Photos/iCloud to Android Ultra HDR & Motion Photo migrator."
        ),
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="cmd", required=True)

    p_doctor = sub.add_parser("doctor", help="Check Python packages and external binary versions.")
    p_doctor.add_argument(
        "--config", type=Path, help="JSON file mapping exiftool/ultrahdr_app/ffmpeg."
    )

    p_profiles = sub.add_parser(
        "profiles", help="List available Android target compatibility profiles."
    )
    p_profiles.add_argument("--json", action="store_true", help="Emit machine-readable JSON.")

    p_plan = sub.add_parser(
        "plan", help="Catalog sources and create a deterministic migration plan."
    )
    src_group = p_plan.add_mutually_exclusive_group(required=True)
    src_group.add_argument("--input", type=Path, help="Read-only local source folder.")
    src_group.add_argument("--library", type=Path, help="Read-only macOS .photoslibrary bundle.")
    src_group.add_argument(
        "--manifest", type=Path, help="Explicit JSON catalog (schema_version=1)."
    )
    p_plan.add_argument(
        "--work", type=Path, required=True, help="Empty directory for snapshots/logs."
    )
    p_plan.add_argument("--output", type=Path, required=True, help="Empty media delivery root.")
    p_plan.add_argument(
        "--target", choices=profile_names, required=True, help="Target device profile."
    )
    p_plan.add_argument(
        "--limit", type=int, help="Run an explicit trial on the first N cataloged assets."
    )
    p_plan.add_argument(
        "--album-mode",
        choices=("albums-only", "camera-and-albums", "flat-camera"),
        default="albums-only",
        help="How album memberships map to DCIM/Camera vs Pictures/<album>.",
    )
    p_plan.add_argument(
        "--naming",
        choices=("profile", "compact", "underscored"),
        default="profile",
        help="Filename timestamp formatting policy.",
    )
    p_plan.add_argument("--config", type=Path, help="JSON tool config.")

    p_run = sub.add_parser("run", help="Execute or resume conversions from an existing plan.")
    p_run.add_argument("--work", type=Path, required=True, help="Work directory created by plan.")
    p_run.add_argument(
        "--workers",
        type=int,
        default=1,
        help="Parallel worker count (1=sequential, 0=auto up to 4).",
    )
    p_run.add_argument("--config", type=Path, help="Optional JSON tool config.")
    p_run.add_argument("--quiet", action="store_true", help="Suppress per-asset progress lines.")

    p_status = sub.add_parser("status", help="Inspect current batch progress.")
    p_status.add_argument("--work", type=Path, required=True)

    p_audit = sub.add_parser("audit", help="Independently verify plan, outputs, hashes, and media.")
    p_audit.add_argument("--work", type=Path, required=True)

    p_convert = sub.add_parser("convert", help="Convert one Apple HDR HEIC (and optional video).")
    p_convert.add_argument("input", type=Path)
    p_convert.add_argument("output", type=Path)
    p_convert.add_argument(
        "--auto-name", action="store_true", help="Treat OUTPUT as target directory."
    )
    p_convert.add_argument("--video", type=Path, help="Paired Apple Live Photo MOV/MP4.")
    p_convert.add_argument(
        "--video-mode",
        choices=("normalize", "copy"),
        default="normalize",
        help="normalize remuxes video and encodes AAC; copy is for pre-tested inputs only.",
    )
    p_convert.add_argument("--compatibility", choices=profile_names, default="standard")
    p_convert.add_argument(
        "--naming",
        choices=("compact", "underscored"),
        default=None,
        help="Override --auto-name timestamp format.",
    )
    p_convert.add_argument("--presentation-timestamp-us", type=int, default=-1)
    p_convert.add_argument("--base-quality", type=bounded_quality, default=95)
    p_convert.add_argument("--gain-quality", type=bounded_quality, default=95)
    p_convert.add_argument("--headroom-override", type=float)
    p_convert.add_argument("--exiftool")
    p_convert.add_argument("--ultrahdr-app")
    p_convert.add_argument("--ffmpeg")
    p_convert.add_argument("--display-p3-icc", type=Path)
    p_convert.add_argument("--overwrite", action="store_true")
    p_convert.add_argument("--json", action="store_true")

    p_verify = sub.add_parser("verify", help="Verify an Ultra HDR or Motion Photo JPEG.")
    p_verify.add_argument("file", type=Path)
    p_verify.add_argument("--ultrahdr-app", help="Path to Google ultrahdr_app binary.")
    p_verify.add_argument("--json", action="store_true")

    return parser


def main(argv: list[str] | None = None) -> int:
    """CLI main entry point."""
    parser = build_parser()
    args = parser.parse_args(argv)

    if args.cmd == "profiles":
        profiles = [p.to_dict() for p in list_profiles()]
        if args.json:
            print(json.dumps(profiles, ensure_ascii=False, indent=2))
        else:
            for p in profiles:
                print(f"{p['name']:10s} [{p['status']}]  {p['display_name']}")
                print(f"           naming={p['naming_style']}  {p['summary']}")
        return 0

    if args.cmd == "verify":
        report = verify_file(args.file, args.ultrahdr_app)
        print(format_report_json(report) if args.json else format_report_text(report))
        return 0 if report.valid else 2

    if args.cmd == "convert":
        try:
            result = convert_file(
                args.input,
                args.output,
                video_path=args.video,
                video_mode=args.video_mode,
                compatibility=args.compatibility,
                presentation_timestamp_us=args.presentation_timestamp_us,
                base_quality=args.base_quality,
                gain_quality=args.gain_quality,
                headroom_override=args.headroom_override,
                auto_name=args.auto_name,
                naming_style=args.naming,
                overwrite=args.overwrite,
                exiftool=args.exiftool,
                ultrahdr_app=args.ultrahdr_app,
                ffmpeg=args.ffmpeg,
                display_p3_icc=args.display_p3_icc,
            )
        except (ConversionError, OSError, subprocess.SubprocessError, ValueError) as exc:
            print(f"ERROR: {exc}", file=sys.stderr)
            return 2
        if args.json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(
                f"Created {result['output']} — headroom {result['headroom']:.4g}x "
                f"({result['headroom_source']}), verified with libultrahdr"
            )
        return 0

    try:
        if args.cmd == "doctor":
            out = {"status": "READY", "tools": toolchain(args.config), "engine_hash": engine_hash()}
        elif args.cmd == "plan":
            out = plan_batch(
                work=args.work,
                output=args.output,
                target=args.target,
                input_dir=args.input,
                library=args.library,
                manifest=args.manifest,
                limit=args.limit,
                album_mode=args.album_mode,
                naming=args.naming,
                config=args.config,
            )
        elif args.cmd == "run":
            out = run_batch(args.work, config=args.config, workers=args.workers, quiet=args.quiet)
        elif args.cmd == "audit":
            out = audit_batch(args.work)
        else:
            out = status_batch(args.work)

        print(json.dumps(out, ensure_ascii=False, indent=2))
        if (
            out.get("status") == "FAILED"
            or out.get("counts", {}).get("failed")
            or out.get("counts", {}).get("blocked")
        ):
            return 2
        return 0
    except Exception as exc:
        print(
            json.dumps(
                {
                    "status": "NEEDS_ATTENTION",
                    "error_code": getattr(exc, "code", "UNEXPECTED_ERROR"),
                    "message": str(exc)[-2000:],
                },
                ensure_ascii=False,
                indent=2,
            ),
            file=sys.stdout,
        )
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
