import CoreGraphics
import Foundation
import ImageIO
import MediaKitCore
import UniformTypeIdentifiers

enum ImageInspector {
  static let byteLimit = 32 * 1024 * 1024

  static func inspect(_ url: URL) async throws -> Inspection {
    try await Task.detached(priority: .userInitiated) {
      guard url.isFileURL else { throw InspectionError.unavailable }
      let scoped = url.startAccessingSecurityScopedResource()
      defer { if scoped { url.stopAccessingSecurityScopedResource() } }

      let cloud = try url.resourceValues(forKeys: [
        .isUbiquitousItemKey, .ubiquitousItemDownloadingStatusKey,
      ])
      guard cloud.isUbiquitousItem != true || cloud.ubiquitousItemDownloadingStatus == .current
      else { throw InspectionError.unavailable }

      var coordinationError: NSError?
      var result: Result<Inspection, Error>?
      NSFileCoordinator().coordinate(
        readingItemAt: url, options: .withoutChanges, error: &coordinationError
      ) { location in
        result = Result {
          let values = try location.resourceValues(forKeys: [
            .isRegularFileKey, .isSymbolicLinkKey, .fileSizeKey,
          ])
          guard values.isRegularFile == true, values.isSymbolicLink != true,
            let size = values.fileSize, size >= 0
          else { throw InspectionError.unavailable }
          guard size <= byteLimit else { throw InspectionError.tooLarge }
          let file = try FileHandle(forReadingFrom: location)
          defer { try? file.close() }
          // Inspect a bounded snapshot inside the scope. Never follow a provider redirect again.
          guard let data = try file.read(upToCount: size + 1), data.count == size
          else { throw InspectionError.malformed }
          return try inspect(data: data)
        }
      }
      guard coordinationError == nil, let result else { throw InspectionError.unavailable }
      return try result.get()
    }.value
  }

  static func inspect(data: Data) throws -> Inspection {
    guard data.count <= byteLimit else { throw InspectionError.tooLarge }
    let options = [kCGImageSourceShouldCache: false] as CFDictionary
    guard let source = CGImageSourceCreateWithData(data as CFData, options),
      let type = CGImageSourceGetType(source)
    else { throw InspectionError.malformed }
    guard (type as String) == UTType.heic.identifier else {
      let format: SourceImageFormat
      switch type as String {
      case UTType.png.identifier: format = .png
      case UTType.jpeg.identifier: format = .jpeg
      default: format = .other
      }
      throw InspectionError.rejected(.unsupportedFormat(format))
    }
    try requireSingleImage(CGImageSourceGetCount(source))
    let container = try StillContainer(data)
    guard
      let properties = CGImageSourceCopyPropertiesAtIndex(source, 0, options) as? [CFString: Any],
      let width = integer(properties[kCGImagePropertyPixelWidth]),
      let height = integer(properties[kCGImagePropertyPixelHeight]),
      width > 0, height > 0
    else { throw InspectionError.malformed }
    // Bound the raster before requesting any decoded representation.
    guard width <= 16_384, height <= 16_384, width <= 48_000_000 / height
    else { throw InspectionError.rejected(.dimensionsExceedLimit) }
    guard container.dimensions == PixelDimensions(width: width, height: height)
    else { throw InspectionError.uncertain }

    let orientation = try readOrientation(properties, transform: container.orientation)
    if let maker = properties[kCGImagePropertyMakerAppleDictionary] as? NSDictionary,
      maker["17"] != nil || maker[17] != nil
    {
      throw InspectionError.rejected(.unsupportedContent(.auxiliaryData))
    }
    if CGImageSourceCopyAuxiliaryDataInfoAtIndex(source, 0, kCGImageAuxiliaryDataTypeHDRGainMap)
      != nil
    {
      throw InspectionError.rejected(.unsupportedDynamicRange(.hdr))
    }
    if let model = properties[kCGImagePropertyColorModel],
      model as? String != (kCGImagePropertyColorModelRGB as String)
    {
      throw InspectionError.rejected(.unsupportedColorSpace(.other))
    }
    if let declared = properties[kCGImagePropertyDepth], integer(declared) != 8 {
      throw InspectionError.rejected(.unsupportedBitDepth(integer(declared)))
    }
    if let declared = properties[kCGImagePropertyHasAlpha] {
      guard let hasAlpha = declared as? Bool else { throw InspectionError.uncertain }
      if hasAlpha { throw InspectionError.rejected(.unsupportedAlpha(.present)) }
    }

    guard let image = CGImageSourceCreateImageAtIndex(source, 0, options),
      CGImageSourceGetStatus(source) == .statusComplete,
      CGImageSourceGetStatusAtIndex(source, 0) == .statusComplete,
      image.width == width, image.height == height
    else { throw InspectionError.malformed }
    let space = try classify(container.color, raster: image.colorSpace)
    return try Inspection(
      source: ImageConversionRequest(
        format: .heic, dimensions: container.dimensions, orientation: orientation,
        content: .singleStill, dynamicRange: .sdr, bitsPerComponent: image.bitsPerComponent,
        alpha: alpha(image.alphaInfo), colorSpace: space), snapshot: data)
  }

  static func requireSingleImage(_ count: Int) throws {
    guard count > 0 else { throw InspectionError.malformed }
    guard count == 1 else { throw InspectionError.rejected(.unsupportedContent(.multipleImages)) }
  }

  static func integer(_ value: Any?) -> Int? {
    guard let number = value as? NSNumber, CFGetTypeID(number) != CFBooleanGetTypeID()
    else { return nil }
    return Int(exactly: number.doubleValue)
  }

  static func readOrientation(
    _ properties: [CFString: Any], transform: ImageOrientation?
  ) throws -> ImageOrientation {
    let tiff = properties[kCGImagePropertyTIFFDictionary] as? [CFString: Any]
    var result = transform
    for tag in [properties[kCGImagePropertyOrientation], tiff?[kCGImagePropertyTIFFOrientation]] {
      guard let tag else { continue }
      guard let value = integer(tag).flatMap(ImageOrientation.init(rawValue:)),
        result == nil || result == value
      else {
        throw InspectionError.rejected(.unknownOrientation)
      }
      result = value
    }
    guard let result else { throw InspectionError.rejected(.unknownOrientation) }
    return result
  }

  static func alpha(_ info: CGImageAlphaInfo) -> ImageAlpha {
    switch info {
    case .none, .noneSkipFirst, .noneSkipLast: return .absent
    case .first, .last, .premultipliedFirst, .premultipliedLast, .alphaOnly: return .present
    @unknown default: return .unknown
    }
  }

  static func classify(_ declared: StillContainer.Color, raster: CGColorSpace?) throws
    -> ImageColorSpace
  {
    func known(_ space: CGColorSpace?) throws -> ImageColorSpace {
      guard let space, space.model == .rgb else {
        throw InspectionError.rejected(.unsupportedColorSpace(.unknown))
      }
      if space.name == CGColorSpace.sRGB { return .sRGB }
      if space.name == CGColorSpace.displayP3 { return .displayP3 }
      throw InspectionError.rejected(.unsupportedColorSpace(.other))
    }
    let color: ImageColorSpace
    switch declared {
    case .standard(let space): color = space
    case .icc(let profile): color = try known(CGColorSpace(iccData: profile as CFData))
    }
    guard try known(raster) == color else { throw InspectionError.uncertain }
    return color
  }
}
