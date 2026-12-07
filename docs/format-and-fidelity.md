# Format & Fidelity Invariants

This document defines the mathematical model, container invariants, and verification rules preserved across `ap2a`.

## Apple Gain Map to Ultra HDR Math

Apple's documented gain map is an 8-bit single-channel auxiliary image (`urn:com:apple:photo:2020:aux:hdrgainmap`). For normalized code value `v` in `[0, 1]`, linearize via the inverse Rec.709 transfer function:

```text
g = v / 4.5                              when v < 0.081
g = ((v + 0.099) / 1.099)^(1 / 0.45)    otherwise
```

Given linear image headroom `H`:

```text
pixel_gain = 1 + (H - 1) * g
```

`H` is read from `XMP:HDRGainMapHeadroom` when present; otherwise stops are computed from Apple MakerNote tags 33 (`HDRHeadroom`) and 48 (`HDRGain`):

```text
if maker33 < 1:
  stops = -20 * maker48 + 1.8       when maker48 <= 0.01
  stops = -0.101 * maker48 + 1.601  otherwise
else:
  stops = -70 * maker48 + 3.0       when maker48 <= 0.01
  stops = -0.303 * maker48 + 2.303  otherwise

H = 2^max(stops, 0)
```

Target Ultra HDR maps use `min_content_boost=1.0`, `max_content_boost=H`, `gamma=1.0`, and zero SDR/HDR offsets:

```text
recovery = log2(pixel_gain) / log2(H)
encoded_recovery = round(clamp(recovery, 0, 1) * 255)
```

If Apple gain-map auxiliary pixels are present without valid headroom metadata, `ap2a` refuses to invent HDR brightness.

## Container Layout

Standard / OPPO Motion Photo:

```text
[Primary JPEG through EOI]
[GainMap JPEG through EOI]
[Optional MP4/MOV video through EOF]
```

HONOR (`--target honor` / `--compatibility honor`) when motion video is present:

```text
[Primary JPEG through EOI]
[GainMap JPEG through EOI]
[MP4 video]
[60-byte ASCII v2 LIVE footer]
```

## Color & EXIF Safety

- Primary JPEGs require an embedded ICC profile. When an Apple HEIC tags the primary image via Display P3 NCLX (`color_primaries=12`, `transfer_characteristics in {1, 13}`) without an embedded ICC blob, `ap2a` attaches a self-contained CC0 Display P3 ICC profile (or a user-supplied `DISPLAY_P3_ICC` file). Untagged inputs are blocked.
- HEIC EXIF blocks can carry large padding or previews exceeding JPEG's single APP1 limit, or pre-transpose orientation tags. `ap2a` re-serializes parsed EXIF dictionaries after `exif_transpose` and audits capture date/offset/exposure/GPS fields against the source.
- MPF describes only the Primary and GainMap JPEGs (or Primary alone for SDR Motion Photos). Secondary MPEntry offsets are relative to the MPF TIFF header, so MPF is always regenerated after any XMP edit.
- JPEG parsing uses byte-stuffing-aware marker scanning with native `bytes.find` in entropy scans—never global `FFD8`/`FFD9`/`ftyp` searches.

## Video Color Safety

ExifTool/ISO color codes and FFmpeg CLI enum numbers differ. `video_color.py` translates ISO `ColorPrimaries`, `TransferCharacteristics`, and `MatrixCoefficients` explicitly to named FFmpeg arguments (`+write_colr`), probes the decoded primary track with `showinfo`, and hashes video packet PTS/DTS and elementary NAL payloads (retaining SEI/Dolby units) to prove remuxing did not alter picture content.

## References

- Apple: [Applying Apple HDR effect to your photos](https://developer.apple.com/documentation/appkit/applying-apple-hdr-effect-to-your-photos)
- Apple: [Live Photo movie metadata](https://developer.apple.com/documentation/avfoundation/avcapturephotosettings/livephotomoviemetadata)
- Android: [Ultra HDR Image Format](https://developer.android.com/media/platform/hdr-image-format)
- Android: [Motion Photo Format](https://developer.android.com/media/platform/motion-photo-format)
- Google: [libultrahdr](https://github.com/google/libultrahdr)
