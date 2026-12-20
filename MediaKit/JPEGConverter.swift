import CoreGraphics
import Foundation
import ImageIO
import MediaKitCore
import UniformTypeIdentifiers

enum JPEGConverter {
  static func convert(_ selection: Inspection) throws -> JPEGOutput {
    try makeOutput(selection, encode: encode)
  }

  // Keep the validation gate mandatory, including when tests inject a failed encoder.
  static func makeOutput(
    _ selection: Inspection, encode: (CGImage, Double) throws -> Data
  ) throws -> JPEGOutput {
    try Task.checkCancellation()
    let bytes = selection.snapshot
    guard let checked = try? ImageInspector.inspect(data: bytes),
      checked.source == selection.source, checked.plan == selection.plan
    else { throw ConversionError.invalidSource }
    try Task.checkCancellation()
    // Release decoder temporaries before encoding and reopening the output.
    let image = try autoreleasepool { try render(checked) }
    try Task.checkCancellation()
    return try finish(image, plan: checked.plan, encode: encode)
  }

  static func finish(
    _ image: CGImage, plan: ImageConversionPlan,
    encode: (CGImage, Double) throws -> Data = JPEGConverter.encode
  ) throws -> JPEGOutput {
    let encoded = try autoreleasepool { try encode(image, plan.output.quality) }
    try Task.checkCancellation()
    guard let profile = sRGBProfile else { throw ConversionError.render }
    let clean = try JPEGContainer.sanitized(encoded, profile: profile)
    try Task.checkCancellation()
    let dimensions = plan.output.dimensions
    try validate(clean, expected: dimensions)
    try Task.checkCancellation()
    return JPEGOutput(bytes: clean, dimensions: dimensions)
  }

  private static let sRGB = CGColorSpace(name: CGColorSpace.sRGB)
  private static let sRGBProfile: Data? = {
    guard let profile = sRGB?.copyICCData() else { return nil }
    return profile as Data
  }()

  private static func render(_ inspection: Inspection) throws -> CGImage {
    guard let source = CGImageSourceCreateWithData(inspection.snapshot as CFData, nil)
    else { throw ConversionError.decode }
    let size = inspection.plan.output.dimensions
    let original = inspection.source.dimensions
    let edge = max(size.width, size.height)
    let decodeLimit = min(max(original.width, original.height), edge + 16)
    let raster: CGImage?
    if max(original.width, original.height) > edge {
      // Decode from the primary image, never an embedded thumbnail. Leave the
      // stored axes unchanged. A small margin accommodates decoder rounding.
      let options: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: false,
        kCGImageSourceThumbnailMaxPixelSize: decodeLimit,
        kCGImageSourceShouldCacheImmediately: true,
      ]
      raster = CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary)
    } else {
      raster = CGImageSourceCreateImageAtIndex(
        source, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary)
    }
    guard let raster, CGImageSourceGetStatusAtIndex(source, 0) == .statusComplete,
      raster.width <= original.width, raster.height <= original.height,
      (edge...decodeLimit).contains(max(raster.width, raster.height)),
      min(raster.width, raster.height) >= min(size.width, size.height),
      abs(raster.width * original.height - raster.height * original.width)
        <= max(original.width, original.height),
      raster.bitsPerComponent == 8, let space = raster.colorSpace,
      space.name == CGColorSpace.sRGB || space.name == CGColorSpace.displayP3
    else { throw ConversionError.decode }
    try Task.checkCancellation()
    return try draw(raster, plan: inspection.plan)
  }

  static func draw(_ raster: CGImage, plan: ImageConversionPlan) throws -> CGImage {
    let size = plan.output.dimensions
    guard let sRGB,
      let context = CGContext(
        data: nil, width: size.width, height: size.height, bitsPerComponent: 8,
        bytesPerRow: 0, space: sRGB, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
    else { throw ConversionError.render }
    context.interpolationQuality = .high
    context.setRenderingIntent(.relativeColorimetric)
    context.scaleBy(x: CGFloat(size.width), y: CGFloat(size.height))
    context.concatenate(transform(plan.orientationToApply))
    context.draw(raster, in: CGRect(x: 0, y: 0, width: 1, height: 1))
    guard let image = context.makeImage() else { throw ConversionError.render }
    return image
  }

  // Map the unit square in Quartz's bottom-left coordinate system. This is
  // the only orientation operation, including transposed and reflected cases.
  private static func transform(_ orientation: ImageOrientation) -> CGAffineTransform {
    switch orientation {
    case .up: return .identity
    case .upMirrored: return CGAffineTransform(a: -1, b: 0, c: 0, d: 1, tx: 1, ty: 0)
    case .down: return CGAffineTransform(a: -1, b: 0, c: 0, d: -1, tx: 1, ty: 1)
    case .downMirrored: return CGAffineTransform(a: 1, b: 0, c: 0, d: -1, tx: 0, ty: 1)
    case .leftMirrored: return CGAffineTransform(a: 0, b: -1, c: -1, d: 0, tx: 1, ty: 1)
    case .right: return CGAffineTransform(a: 0, b: -1, c: 1, d: 0, tx: 0, ty: 1)
    case .rightMirrored: return CGAffineTransform(a: 0, b: 1, c: 1, d: 0, tx: 0, ty: 0)
    case .left: return CGAffineTransform(a: 0, b: 1, c: -1, d: 0, tx: 1, ty: 0)
    }
  }

  private static func encode(_ image: CGImage, quality: Double) throws -> Data {
    let buffer = NSMutableData()
    guard
      let destination = CGImageDestinationCreateWithData(
        buffer as CFMutableData, UTType.jpeg.identifier as CFString, 1, nil)
    else { throw ConversionError.encode }
    let properties: [CFString: Any] = [
      kCGImageDestinationLossyCompressionQuality: quality,
      kCGImageDestinationEmbedThumbnail: false,
      kCGImagePropertyJFIFDictionary: [kCGImagePropertyJFIFIsProgressive: false],
    ]
    CGImageDestinationAddImage(destination, image, properties as CFDictionary)
    guard CGImageDestinationFinalize(destination), buffer.length > 0
    else { throw ConversionError.encode }
    return buffer as Data
  }

  static func validate(_ data: Data, expected: PixelDimensions) throws {
    guard (1...2048).contains(expected.width), (1...2048).contains(expected.height),
      let profile = sRGBProfile
    else { throw ConversionError.validation }
    try JPEGContainer.verify(data, profile: profile)
    guard let source = CGImageSourceCreateWithData(data as CFData, nil),
      let type = CGImageSourceGetType(source), type as String == UTType.jpeg.identifier,
      CGImageSourceGetCount(source) == 1,
      let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any],
      ImageInspector.integer(properties[kCGImagePropertyPixelWidth]) == expected.width,
      ImageInspector.integer(properties[kCGImagePropertyPixelHeight]) == expected.height,
      properties[kCGImagePropertyOrientation] == nil
        || ImageInspector.integer(properties[kCGImagePropertyOrientation]) == 1,
      properties[kCGImagePropertyGPSDictionary] == nil,
      properties[kCGImagePropertyExifDictionary] == nil,
      properties[kCGImagePropertyTIFFDictionary] == nil,
      let decoded = CGImageSourceCreateImageAtIndex(
        source, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary),
      CGImageSourceGetStatus(source) == .statusComplete,
      CGImageSourceGetStatusAtIndex(source, 0) == .statusComplete,
      decoded.width == expected.width, decoded.height == expected.height,
      decoded.bitsPerComponent == 8, ImageInspector.alpha(decoded.alphaInfo) == .absent,
      let color = decoded.colorSpace, color.model == .rgb,
      color.name == CGColorSpace.sRGB || color.copyICCData().map({ $0 as Data }) == profile
    else { throw ConversionError.validation }
  }
}
