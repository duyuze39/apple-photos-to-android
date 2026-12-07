---
name: Device Compatibility Report
about: Report real-device gallery validation results for an Android phone / OS skin
title: "[Device] <Brand / Model> (<OS Version>): <Summary>"
labels: ["compatibility"]
---

## Device & Software Environment
- **Phone Brand & Model**: e.g. Xiaomi 15 Pro / vivo X200 Ultra / Pixel 9 / OPPO / HONOR
- **OS / UI Version**: e.g. HyperOS 2.0 / OriginOS 5 / ColorOS 15 / MagicOS 9
- **System Gallery Version**:
- **Target Profile Tested**: `standard` / `oppo` / `honor` / custom

## Validation Matrix
- [ ] **HDR / ProXDR Display**: System gallery visibly activates HDR gain map without clipping or color shift
- [ ] **Motion / Live Photo Playback**: Motion plays cleanly on long-press or autoplay
- [ ] **Motion Audio**: Audio track plays with motion
- [ ] **Cover Frame & Orientation**: Cover frame timestamp and portrait/landscape orientation are correct
- [ ] **Metadata & Sorting**: Capture date, timezone order, and GPS location match original

## File Transfer Method
How were the output files placed into `DCIM/Camera` or `Pictures/<album>`? (e.g. USB MTP, `adb push`, exFAT drive, Syncthing — please note if any cloud/messaging app recompressed them)

## `ap2a verify --json` Output
```json
// Paste output of `ap2a verify <file> --json` here
```

## Notes / Native Camera Comparison (Optional)
If native motion/HDR samples from this device differ in XMP/MPF/trailer layout, describe findings here.
