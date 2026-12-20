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
files. It proposes a fresh UUID-based name and never writes to the source URL.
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

## Build and test

Open `MediaKit.xcodeproj` with Xcode and choose the shared **MediaKit** scheme.
Use an iPhone simulator running iOS 18 or newer. The deployment target remains
provisional. iPhone 12 is the intended hardware qualification baseline. The
project uses example identifiers and has no distribution signing team.

Run **Product → Test** for native tests. Tests use disposable files and synthetic
HEIC and PNG bytes. The UI tests supply fixtures only to debug simulator
builds. They exercise Files presentation and cancellation. Confirm real
provider exports, low-memory behavior and device performance separately.

Run the dependency-free portable planner tests from the repository root.

```sh
swift test --package-path Packages/MediaKitCore
swift test --package-path Packages/MediaKitCore -c release
```

[GNU Affero General Public License v3](LICENSE)
