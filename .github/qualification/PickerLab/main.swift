// Runner-only input preparation. No file-provider path, app code or export destination.
import CoreGraphics
import Foundation
import ImageIO
import UniformTypeIdentifiers

// JPEGContainer.swift from the pinned source needs only this error case.
enum ConversionError: Error { case validation }

let fixture = FileHandle.standardInput.readDataToEndOfFile()
let options: [CFString: Any] = [
  kCGImageSourceCreateThumbnailFromImageAlways: true,
  kCGImageSourceCreateThumbnailWithTransform: true,
  kCGImageSourceThumbnailMaxPixelSize: 64,
]
let buffer = NSMutableData()
guard let input = CGImageSourceCreateWithData(fixture as CFData, nil),
  CGImageSourceGetCount(input) == 1,
  let image = CGImageSourceCreateThumbnailAtIndex(input, 0, options as CFDictionary),
  image.width == 32, image.height == 64,
  let space = CGColorSpace(name: CGColorSpace.sRGB), let profile = space.copyICCData(),
  let context = CGContext(
    data: nil, width: 32, height: 64, bitsPerComponent: 8, bytesPerRow: 128,
    space: space, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue),
  let target = CGImageDestinationCreateWithData(
    buffer as CFMutableData, UTType.jpeg.identifier as CFString, 1, nil)
else { exit(2) }
context.draw(image, in: CGRect(x: 0, y: 0, width: 32, height: 64))
guard let upright = context.makeImage() else { exit(3) }
let properties: [CFString: Any] = [
  kCGImageDestinationLossyCompressionQuality: 0.85,
  kCGImageDestinationEmbedThumbnail: false,
  kCGImagePropertyJFIFDictionary: [kCGImagePropertyJFIFIsProgressive: false],
]
CGImageDestinationAddImage(target, upright, properties as CFDictionary)
guard CGImageDestinationFinalize(target) else { exit(4) }
let result = try JPEGContainer.sanitized(buffer as Data, profile: profile as Data)
try JPEGContainer.verify(result, profile: profile as Data)
FileHandle.standardOutput.write(result)
