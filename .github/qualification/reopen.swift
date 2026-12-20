// Independent macOS check of the two synthetic Files exports. No file writes or path logging.
import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

func valid(_ path: String) -> Bool {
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
    space.name == CGColorSpace.sRGB || CFEqual(space, srgb)
  else { return false }
  return true
}

let inputs = CommandLine.arguments.dropFirst()
guard inputs.count == 2, inputs.allSatisfy(valid) else { exit(1) }
