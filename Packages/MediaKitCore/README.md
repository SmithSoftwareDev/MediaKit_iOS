# MediaKitCore

A dependency-free Swift library for planning a single HEIC-to-JPEG conversion.
It accepts facts supplied by a caller. It does not inspect files, decode pixels,
encode a JPEG, or modify the original.

## Planning contract

Pass an `ImageConversionRequest` to `ImageConversionPlanner.plan(_:)`. The result
is either an `ImageConversionPlan` or the first `ImagePlanningError` in this order.

1. The inspected format must be HEIC. A filename alone is insufficient.
2. Both stored pixel counts must be positive. Each must be at most 16,384,
   with at most 48,000,000 pixels in total. These are policy limits.
3. Supply a known EXIF orientation (1 through 8) for the stored raster.
4. Confirm one still with no sequence, auxiliary content, gain map or paired media.
5. Confirm SDR, 8 bits per component, no alpha channel, and sRGB or Display P3,
   in that order.

Use `nil` or `.unknown` for missing or contradictory metadata. The planner
requires confirmed values and rejects ambiguous input.

## Output requirements

- Apply `orientationToApply` exactly once, including any reflection. EXIF 5 through 8
  exchange the axes. The output dimensions already account for this transform.
  If a decoder applies it, do not repeat it. Write upright pixels.
- Preserve the displayed aspect ratio. Cap the long edge at 2,048 pixels
  without upscaling. Round the short edge to the nearest pixel, with ties
  upward and a minimum of one pixel.
- Produce a new 8-bit sRGB JPEG at quality 0.85. Convert Display P3 colors
  into sRGB before encoding. Do not copy source metadata. Write only the
  technical tags required for correct display.

For example, a 4,032 × 3,024 raster with EXIF 6 needs a clockwise quarter-turn
and yields a 1,536 × 2,048 plan. An upright 640 × 480 raster stays 640 × 480.

The caller remains responsible for accurate inspection, color management,
safe file handling, and validating the encoded result. A plan cannot guarantee
codec availability, fidelity, or file size.

## Tests

Use Swift 6.0 or newer from this directory.

```sh
swift test
swift test -c release
```

Licensed under the [GNU Affero General Public License v3](../../LICENSE).
