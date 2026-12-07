# Device Compatibility Profiles & Validation Levels

`ap2a` isolates vendor-specific differences behind pluggable `DeviceProfile` implementations under `src/apple_photos_to_android/profiles/`.

## Built-in Profiles

### `standard`
Writes standards-compliant Google Ultra HDR (`hdrgm` XMP + ISO/TS 21496-1 + two-image MPF) and Android Motion Photo 1.0 (`Camera:MotionPhoto`, `Primary -> GainMap -> MotionPhoto` GContainer directory, video ending at EOF). Use this for Google Photos, Pixel, Samsung Galaxy, and general Android targets.

### `oppo` (ColorOS / ProXDR Calibrated)
Builds on `standard` while adding compatibility markers calibrated against native ColorOS HDR Motion Photo captures:

- Serializes the Google camera namespace with the `GCamera` prefix alongside OPlus `OpCamera` attributes (`MotionPhotoOwner="oplus"`, `OLivePhotoVersion="2"`, `VideoLength`, `MotionPhotoEnable`, `MotionPhotoEditorFlag`, `MotionPhotoPrimaryPresentationTimestampUs`).
- Writes byte-exact EXIF `UserComment=oplus_12913213696\0` as raw EXIF undefined bytes (bypassing ExifTool's default 8-byte character-code header).
- Sets explicit `Item:Padding="0"` and primary `Item:Length="0"` attributes matching native GContainer directories.
- Extracts Apple `StillImageTime` metadata track timestamps (clamping tiny decimal rounding residues within `-1000 us` to `0`, rejecting larger negative gaps).
- Preserves the valid two-image Ultra HDR MPF (never reproducing stale MPF primary-size defects or copying device-specific private edit trailers).

> **Note**: Private `OpCamera` and `UserComment` markers reflect empirical calibration against ColorOS captures rather than a published vendor specification. Always run a small trial on your target OS/Gallery version before bulk migration.

### `honor` (MagicOS Experimental)
See [honor-profile.md](honor-profile.md). Retains static Ultra HDR (`Primary` + `GainMap` GContainer, two-image MPF, ISO 21496-1) followed by MP4 video and HONOR's 60-byte `v2` LIVE footer. Because video does not reach EOF, it does not emit Android Motion Photo 1.0 `MotionPhoto` XMP items.

## Validation Levels

Do not collapse structural checks into hardware gallery compatibility:

1. **Structural**: `ap2a verify` confirms JPEG marker scanning, XMP/GContainer lengths, MPF offsets, ICC, ISO metadata, and video box/NAL integrity.
2. **Reference Decoder**: Google `ultrahdr_app -m 1 -j ... -P` accepts the still portion.
3. **Visual HDR**: Target HDR display visibly activates the gain map without clipping, halos, or color shift.
4. **Gallery Playback**: Target phone gallery tags the photo as HDR/ProXDR and plays motion + audio with accurate cover frame and capture timestamp.

Levels 1 and 2 are enforced automatically by `ap2a`. Levels 3 and 4 require real hardware testing via lossless file transfer (e.g., USB MTP, `adb push`, or exFAT drive without messaging-app recompression).

## Video Normalization Rationale

Android's Motion Photo specification permits both `video/mp4` and `video/quicktime`, but Apple Live Photo `.mov` files often contain QuickTime PCM audio that many Android stock galleries fail to decode. Default `--video-mode normalize` keeps the original compressed video stream bit-for-bit (`-c:v copy`) while normalizing audio to stereo AAC (`mp4a`) inside an MP4 container (`+faststart`).
