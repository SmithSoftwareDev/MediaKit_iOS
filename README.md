# MediaKit

MediaKit is an offline iPhone image inspector with a HEIC-to-JPEG **plan preview**.
It shows the proposed upright size and color settings. It currently has no encoder,
export action, media library, account, analytics or network service.

## Try the preview

Open `MediaKit.xcodeproj` in Xcode with Swift 6 and the iOS 18 SDK or newer.
Choose the shared **MediaKit** scheme and an iPhone simulator running iOS 18 or
later. Run the app and choose a local image in Files. The deployment target is
provisional. iPhone 12 is the intended hardware test baseline. No hardware
allowlist, signing team or production identifier is configured. The
`org.example` identifiers are placeholders.

## Inspection boundary

- The app balances granted security scopes, coordinates a read and inspects one
  in-memory snapshot of a regular file up to 32 MiB. It keeps only the preview
  facts, never writes to the original and does not log paths or photo metadata.
  Use **On My iPhone** for offline selection. Files providers control their own
  downloads and caches. The app rejects known iCloud items that are not current.
- Image I/O identifies the bytes and supplies image properties and a raster
  descriptor. A bounded HEIF structure check requires one HEVC still, ordinary
  boxes, a single contiguous extent per item, and directly associated properties.
  It permits an optional Exif item. It rejects grids, additional images, auxiliary
  items, gain maps, timed tracks, unknown properties and unsupported box layouts.
  Many camera originals, including some iPhone photos, will be rejected.
- Orientation must be known and consistent, including reflections. Dimensions
  must agree and stay within 16,384 pixels per side and 48 megapixels. Only
  opaque 8-bit SDR with matching sRGB or Display P3 evidence is accepted. The
  color declaration must use supported nclx values or a recognized ICC profile.
  A preview cannot establish full pixel decodability, verify an external paired
  file, or guarantee output fidelity.
- [MediaKitCore](Packages/MediaKitCore/README.md) calculates the upright JPEG
  dimensions without upscaling, with a 2,048-pixel long-edge limit. A future
  encoder would need to apply the orientation once and color-manage the output.

## Tests

Use **Product → Test** with the shared scheme for the iOS unit, integration and
accessibility tests. They use synthetic HEIC and PNG bytes. Filesystem tests
write only to their own disposable directory. Preview UI tests supply the same
tiny fixtures in debug simulator builds. A separate UI test opens and cancels
the system file picker.

Run the portable package tests independently from the repository root.

```sh
swift test --package-path Packages/MediaKitCore
swift test --package-path Packages/MediaKitCore -c release
```

[GNU Affero General Public License v3](LICENSE)
