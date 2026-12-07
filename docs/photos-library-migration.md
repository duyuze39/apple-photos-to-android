# macOS Photos Library Migration Guide

`ap2a` includes a zero-dependency, read-only SQLite adapter for `.photoslibrary` packages on macOS—no `osxphotos`, Photos UI scripting, or AppleScript required.

## Safety Boundaries

- **Never open Photos.sqlite read-write**: `ap2a plan` opens `database/Photos.sqlite?mode=ro` and copies it (including live WAL state) into `--work/source/Photos.sqlite` using SQLite's online backup API.
- **No silent cloud downloads**: macOS `SF_DATALESS` cloud placeholders are detected and reported as `SOURCE_NOT_LOCAL` blockers rather than triggering implicit iCloud downloads during planning.
- **No thumbnail fallbacks**: Missing full-resolution originals or edited current renders block explicitly (`SOURCE_MISSING`, `EDITED_RENDER_MISSING`, `EDITED_MOTION_MISSING`).
- **Original naming & edited renders**: Adjusted assets select their observed full current render (`<UUID>_1_201_a.*`, `<UUID>_2_100_a.mov`, `<UUID>_2_0_a.*`) while reading original local capture timestamps (`DateTimeOriginal` / `CreateDate` or `ZDATECREATED + ZTIMEZONEOFFSET`) for deterministic naming. If an edited HDR render preserves its gain-map pixels while stripping MakerNote headroom tags, `ap2a` supplies headroom strictly from the same asset's original file.

## Recommended Workflow

1. **Prepare local originals**: In Photos.app, ensure **Download Originals to this Mac** has completed for the assets you want to migrate, or export a selected subset to a local folder.
2. **Run a small trial first** (20–50 assets):

   ```bash
   ap2a plan --library ~/Pictures/Photos\ Library.photoslibrary \
     --target oppo --limit 30 --work ./trial-work --output ./trial-delivery
   ap2a run --work ./trial-work --workers 4
   ap2a audit --work ./trial-work
   ```

3. **Test on target hardware**: Transfer `./trial-delivery` into the phone over USB/exFAT without recompression and verify HDR/ProXDR, motion playback, audio, cover orientation, and timeline sorting.
4. **Run full catalog migration**: Create fresh empty `--work` and `--output` directories and re-run without `--limit`.

## Schema Compatibility

Apple treats `Photos.sqlite` internals as private implementation details that can evolve across macOS versions. `ap2a` verifies required tables, columns, and album join tables upfront and stops with `PHOTOS_SCHEMA_UNSUPPORTED` rather than guessing. If you hit a new macOS schema layout, please open an issue with the anonymized table schema.
