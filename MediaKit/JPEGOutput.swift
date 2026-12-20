import Foundation
import MediaKitCore

/// The export document owns these bytes. No app-created temporary file needs a lifetime lease.
struct JPEGOutput: Equatable, Sendable {
  let bytes: Data
  let dimensions: PixelDimensions
  let name = JPEGOutput.newName()

  static func newName() -> String { "MediaKit-\(UUID().uuidString)" }
}

enum ConversionError: Error, Equatable {
  case invalidSource, decode, render, encode, validation

  var explanation: String {
    switch self {
    case .invalidSource: return "The selected image no longer matches the plan. Choose it again."
    case .decode: return "The full image could not be read. Choose another HEIC image."
    case .render: return "The image could not be scaled or converted to sRGB."
    case .encode: return "The JPEG encoder could not finish. Try another image."
    case .validation: return "The JPEG failed verification. No file is available to save."
    }
  }
}
