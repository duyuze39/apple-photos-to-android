---
name: apple-photos-to-android
description: Convert and organize Apple Photos/iCloud media for Android (Standard Ultra HDR/Motion Photo, OPPO/ColorOS, or HONOR/MagicOS) using the `ap2a` deterministic batch runner. Use for Apple HDR gain maps, Live Photos, album folders, screenshots, capture-time naming, resumable parallel conversion, and independent audits. Not for inventing HDR, RAW development, arbitrary image editing, or guaranteed Apple round trips.
---

# Apple Photos to Android (`ap2a`)

Use the `ap2a` CLI directly rather than writing ad-hoc migration scripts during routine runs. The runner handles cataloging, `ContentIdentifier` pairing, collision-safe naming, routing, checkpoints, and independent verification.

## Routine Execution

1. Confirm the source (`--input`, `--library`, or `--manifest`), target profile (`standard`, `oppo`, or `honor`), and separate `--work` / `--output` directories outside the source tree. Keep all `.photoslibrary` packages and input folders strictly read-only.
2. Run `ap2a doctor` (passing `--config` if custom binary paths are needed). Stop if any dependency fails.
3. Run `ap2a plan` with an explicit trial `--limit` (typically `20`–`50`) on first-time targets or source libraries unless a full run is already validated and authorized. Inspect counts and blocker codes.
4. Run `ap2a run --work WORK --workers 4`. Re-running `run` safely resumes interrupted jobs without reprocessing already-verified canonical outputs. Use `ap2a status --work WORK` to check progress.
5. Run `ap2a audit --work WORK`. Deliver only when the audit reports `VALID_TRIAL` or `VALID_CATALOG`, and always distinguish file-level validation from real target-device hardware acceptance.

```bash
ap2a doctor
ap2a profiles
ap2a plan --input /abs/INPUT_DIR --target standard --work /abs/WORK --output /abs/DELIVERY --limit 30
ap2a run --work /abs/WORK --workers 4
ap2a status --work /abs/WORK
ap2a audit --work /abs/WORK
```

Single-file HDR/Live conversion and verification:

```bash
ap2a convert /abs/IMG.HEIC /abs/OUT.jpg --video /abs/IMG.MOV --compatibility oppo
ap2a verify /abs/OUT.jpg --json
```

## Non-Negotiable Rules

- Never modify or delete source originals; never overwrite conflicting output files.
- Never fabricate HDR headroom or silently downgrade incomplete/unknown HDR formats to SDR.
- Copy compressed video bitstreams without interpolation or re-encoding; normalize audio to AAC and verify video color fields, rational PTS/DTS, and elementary NAL payloads.
- Report scope (`trial` vs `full_catalog`), unique asset and placement counts, completed/blocked/failed counts, error codes, and hardware testing boundaries accurately.
- Never extrapolate structural verification (`ap2a verify` / `ap2a audit`) into claims of untested Android OS/Gallery compatibility.

For detailed technical invariants and setup instructions, refer to [docs/architecture.md](docs/architecture.md), [docs/compatibility.md](docs/compatibility.md), [docs/format-and-fidelity.md](docs/format-and-fidelity.md), and [docs/setup.md](docs/setup.md).
