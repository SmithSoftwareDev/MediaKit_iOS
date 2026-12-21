// macOS postflight. Standard input contains the pinned, synthetic 64 x 32 HEIC.
// This verifier never calls the app's conversion code and never writes an image.
import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

func pixels(_ image: CGImage) -> [UInt8]? {
  let width = image.width
  let height = image.height
  guard let space = CGColorSpace(name: CGColorSpace.sRGB),
    let context = CGContext(
      data: nil, width: width, height: height, bitsPerComponent: 8,
      bytesPerRow: 4 * width, space: space,
      bitmapInfo: CGBitmapInfo.byteOrder32Big.rawValue | CGImageAlphaInfo.noneSkipLast.rawValue)
  else { return nil }
  context.draw(image, in: CGRect(x: 0, y: 0, width: CGFloat(width), height: CGFloat(height)))
  guard let bytes = context.data else { return nil }
  return withExtendedLifetime(context) {
    Array(
      UnsafeBufferPointer(
        start: bytes.assumingMemoryBound(to: UInt8.self),
        count: 4 * width * height))
  }
}

func valid(_ path: String, expected: [UInt8]) -> Bool {
  let url = URL(fileURLWithPath: path)
  guard let source = CGImageSourceCreateWithURL(url as CFURL, nil),
    let type = CGImageSourceGetType(source), type as String == UTType.jpeg.identifier,
    CGImageSourceGetCount(source) == 1,
    let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
    properties[kCGImagePropertyGPSDictionary] == nil,
    properties[kCGImagePropertyExifDictionary] == nil,
    properties[kCGImagePropertyTIFFDictionary] == nil,
    properties[kCGImagePropertyOrientation] == nil,
    let image = CGImageSourceCreateImageAtIndex(
      source, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary),
    CGImageSourceGetStatusAtIndex(source, 0) == .statusComplete,
    image.width == 32, image.height == 64, image.bitsPerComponent == 8,
    [CGImageAlphaInfo.none, .noneSkipFirst, .noneSkipLast].contains(image.alphaInfo),
    let space = image.colorSpace, let srgb = CGColorSpace(name: CGColorSpace.sRGB),
    space.name == CGColorSpace.sRGB || CFEqual(space, srgb),
    let actual = pixels(image)
  else { return false }
  // The synthetic source requests EXIF 6. Allow at most eight 8-bit levels
  // of JPEG/color conversion error per channel on this uniform fixture.
  for y in 0..<32 {
    for x in 0..<64 {
      for channel in 0..<3 {
        let a = expected[4 * (64 * y + x) + channel]
        let b = actual[4 * (32 * x + (31 - y)) + channel]
        if abs(Int(a) - Int(b)) > 8 { return false }
      }
    }
  }
  return true
}

let original = FileHandle.standardInput.readDataToEndOfFile()
guard let input = CGImageSourceCreateWithData(original as CFData, nil),
  let type = CGImageSourceGetType(input), type as String == UTType.heic.identifier,
  CGImageSourceGetCount(input) == 1, let source = CGImageSourceCreateImageAtIndex(input, 0, nil),
  source.width == 64, source.height == 32, let reference = pixels(source)
else { exit(2) }
let copies = CommandLine.arguments.dropFirst()
guard copies.count == 2 else { exit(3) }
for path in copies {
  guard valid(path, expected: reference) else { exit(4) }
}
