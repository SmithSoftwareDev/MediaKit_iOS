# MediaKit

MediaKit converts a supported HEIC still into a new JPEG on your iPhone. The
app needs no account or network service. It has no ads or analytics.

## Convert an image

1. Tap **Choose image** and select one local HEIC file. For offline use, choose
   **On My iPhone**. Review the source details and proposed output dimensions.
2. Tap **Convert to JPEG**. You can cancel while the app processes the image.
   **JPEG ready** means MediaKit has reopened and verified the result in memory.
3. Tap **Save JPEG** to open Files. Choose a new name or destination. Cancelling
   the save leaves the verified JPEG available. Discarding the in-memory copy
   does not remove a file already saved through Files.

## Privacy and file handling

MediaKit balances granted security scopes and coordinates a read of a regular
file up to 32 MiB. The preview holds one immutable snapshot. Conversion rechecks
those bytes and the plan without reopening the provider URL. If another app
changes the source, choose it again to use the updated version.

Image I/O and Core Graphics run the conversion off the main actor. A large
source uses a bounded primary-image thumbnail request without an orientation
transform. The renderer applies the planned rotation or reflection once, draws
into an opaque 8-bit sRGB bitmap and uses JPEG quality 0.85. The longest edge
is at most 2,048 pixels. Smaller images keep their size.

The app builds a new JPEG from pixels, removes application and comment segments
and writes only a standard JFIF header and the system sRGB ICC profile. It
requires one baseline scan and verifies the marker structure, type, image
count, dimensions, upright presentation, color, depth and opacity by reopening
the result. No source metadata, path or image content is logged.

Only a verified result reaches the system exporter. The app creates no staging
files. Each save suggests a fresh UUID-based name. MediaKit never writes to
the source URL.
Files and the selected provider handle existing names, replacement prompts,
storage, synchronization and any temporary copies they create. Avoid choosing
the original as a replacement destination.

Cancellation and background interruption invalidate unpublished results.
Synchronous codec calls can finish before cancellation takes effect. Changing
selection or discarding the result releases the app's copy. Unexported images
are lost if the process exits.

## Input limits

The [MediaKitCore planner](Packages/MediaKitCore/README.md) requires one opaque
8-bit SDR HEIC still with confirmed sRGB or Display P3 color, known orientation,
up to 48 megapixels and no edge longer than 16,384 pixels. Image I/O must agree
with the supported HEIF structure and color declarations.

The current subset allows one HEVC image with an optional Exif item, ordinary
boxes, contiguous extents and directly associated properties. Grids, auxiliary
images, gain maps, timed tracks, conflicting orientation tags and unknown
layouts are rejected. This excludes many camera originals. An external paired
file cannot be detected from one selected still.

## HEIF orientation

The supported order is a counterclockwise quarter-turn count (`irot`) followed
by a reflection (`imir`) on the rotated image. The values below are the EXIF
orientations for the combined operation. When no rotation is present, use
the zero-turn column. Without either property, a known orientation is still required.

| Reflection | 0 turns | 1 turn | 2 turns | 3 turns |
|---|---:|---:|---:|---:|
| None | 1 | 8 | 3 | 6 |
| 0, exchange top and bottom | 4 | 5 | 2 | 7 |
| 1, exchange left and right | 2 | 7 | 4 | 5 |

The original mirror-only test used the opposite convention. Its two expected
orientations now follow ISO/IEC 23008-12:2022 §6.5.12, reproduced in
[libavif's ImageMirror declaration](https://github.com/AOMediaCodec/libavif/blob/v1.4.2/include/avif/avif.h#L527-L541).
The expected corner colors come from independently decoding asymmetric HEIC
files with libheif 1.23.6 and FFmpeg 9.1. Neither library ships in the app.

MediaKit checks the primary EXIF directory separately from the orientation
reported by Image I/O. A conflicting, duplicated or malformed orientation,
an unlinked EXIF item, or an unsupported transform order prevents conversion.
Matching tags describe one operation. The app requests untransformed pixels
and applies the plan once. The native tests check stored and resized rasters
and the corners of the reopened JPEG.

## Build and test

Open `MediaKit.xcodeproj` with Xcode and choose the shared **MediaKit** scheme.
Use an iPhone simulator running iOS 18 or newer. The deployment target remains
provisional. iPhone 12 is the intended hardware qualification baseline. The
project uses example identifiers and has no distribution signing team.

Run **Product → Test** for native tests. Tests use disposable files and synthetic
HEIC and PNG bytes. The UI tests supply fixtures only to debug simulator
builds. Use a fresh, disposable English simulator for Files tests. The save test
checks the active **On My iPhone** location before using Save. If Save is
unavailable there, it looks for an empty **MediaKit Local Test** folder inside
that location. You can create the folder in Files before running the tests.
The test leaves two synthetic JPEGs in the selected local destination on success.
Third-party providers, iCloud Drive and device performance need separate checks.

Run the dependency-free portable planner tests from the repository root.

```sh
swift test --package-path Packages/MediaKitCore
swift test --package-path Packages/MediaKitCore -c release
```

[GNU Affero General Public License v3](LICENSE)
