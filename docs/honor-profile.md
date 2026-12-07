# HONOR / MagicOS Profile Notes (Experimental)

The `honor` compatibility profile generates static Ultra HDR JPEGs (Display P3 ICC, two-image MPF, GContainer `Primary` + `GainMap`, ISO 21496-1) paired with HONOR's native 60-byte `v2` LIVE moving-photo footer.

## Native Envelope Structure

```text
[Primary JPEG][GainMap JPEG][MP4][60-byte ASCII v2 footer]
```

The trailing 60 bytes consist of three space-padded 20-byte ASCII fields:

| Field | Example | Meaning |
|---|---|---|
| Cover frame | `v2_f42              ` | Zero-based frame index in the embedded MP4 matching the still image |
| Autoplay window | `366:1000            ` | Preview window `<start_ms>:<duration_ms>` (bounded 1-second window) |
| Length marker | `LIVE_6787604        ` | MP4 byte length + 20 (`video_start = file_size - 40 - LIVE_value`) |

This layout aligns with the embodiment described in HONOR patent [CN119052368A](https://patents.google.com/patent/CN119052368A/en) and native moving-photo captures.

## Timestamp & Cover Frame Calibration

- Requires a normalized MP4 (`video/mp4` starting with `ftyp`) and the actual Apple `StillImageTime` metadata timestamp (or explicit `--presentation-timestamp-us`).
- Decodes actual MP4 frame presentation timestamps via FFmpeg `showinfo` (handling variable frame rates accurately), selects the nearest cover frame index, and centers a bounded 1000 ms autoplay preview window around the still timestamp without trimming the underlying MP4 or interpolating/re-encoding video frames.
- Without `--video`, `--compatibility honor` emits a standard static Ultra HDR JPEG.

## Current Evidence & Limitations

- Structural validation, `libultrahdr` probing, EXIF preservation, and video/audio elementary stream audits run automatically.
- Device testing on MagicOS has shown HDR still display and motion activation, while motion audio compatibility and behavior across MagicOS / Gallery releases remain only partially confirmed (boundary start/return-to-still pauses can occur since source video is copied unmodified).
- Treat `honor` as experimental: test 5–10 representative samples via lossless transfer to `DCIM/Camera` before migrating an entire library, and export a parallel `standard` copy if long-term cross-platform Android Motion Photo interoperability is needed.
