import Foundation
import MediaKitCore

/// One immutable selection. The provider URL and security scope never leave the read.
struct Inspection: Equatable, Sendable {
  static let byteLimit = 32 * 1024 * 1024

  // The caller holds the coordinated read and has checked the file type.
  // A short read or growth beyond the observed length invalidates the selection.
  static func readSnapshot(from location: URL, size: Int) throws -> Data {
    guard size > 0 else { throw InspectionError.malformed }
    guard size <= byteLimit else { throw InspectionError.tooLarge }
    let file = try FileHandle(forReadingFrom: location)
    defer { try? file.close() }
    guard let data = try file.read(upToCount: size + 1), data.count == size,
      try file.read(upToCount: 1)?.isEmpty != false
    else { throw InspectionError.malformed }
    return data
  }

  let snapshot: Data
  let source: ImageConversionRequest
  let plan: ImageConversionPlan

  init(source: ImageConversionRequest, snapshot: Data = Data()) throws {
    self.snapshot = snapshot
    self.source = source
    switch ImageConversionPlanner.plan(source) {
    case .success(let plan): self.plan = plan
    case .failure(let error): throw InspectionError.rejected(error)
    }
  }
}

enum InspectionError: Error, Equatable {
  case unavailable
  case tooLarge
  case malformed
  case uncertain
  case rejected(ImagePlanningError)

  var explanation: String {
    switch self {
    case .unavailable: return "Choose one readable image stored on this device."
    case .tooLarge: return "Choose an image of 32 MiB or less."
    case .malformed: return "The file is incomplete or could not be read as an image."
    case .uncertain: return "The image structure or metadata could not be verified."
    case .rejected(let error):
      switch error {
      case .unsupportedFormat: return "Choose a HEIC image. Other file types aren’t supported yet."
      case .invalidDimensions: return "The image has invalid dimensions."
      case .dimensionsExceedLimit:
        return "The image exceeds 48 megapixels or 16,384 pixels per side."
      case .unknownOrientation: return "The image orientation is missing or unclear."
      case .unsupportedContent:
        return "Choose one still image without additional images or auxiliary data."
      case .unsupportedDynamicRange:
        return "Only confirmed SDR images without HDR gain maps are supported."
      case .unsupportedBitDepth: return "The image must have 8 bits per color component."
      case .unsupportedAlpha: return "Choose an image with no transparency or alpha channel."
      case .unsupportedColorSpace: return "The color space must be confirmed as sRGB or Display P3."
      }
    }
  }
}

extension ImageOrientation {
  var displayName: String {
    switch self {
    case .up: return "Upright"
    case .upMirrored: return "Upright, mirrored"
    case .down: return "Upside down"
    case .downMirrored: return "Upside down, mirrored"
    case .leftMirrored: return "Left, mirrored"
    case .right: return "Right"
    case .rightMirrored: return "Right, mirrored"
    case .left: return "Left"
    }
  }
}
