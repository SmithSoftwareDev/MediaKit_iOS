/// Stored pixel counts on input, upright pixel counts on output.
/// Raw input may be invalid. The planner checks it before doing arithmetic.
public struct PixelDimensions: Equatable, Sendable {
  public let width: Int
  public let height: Int

  public init(width: Int, height: Int) {
    self.width = width
    self.height = height
  }
}

public enum SourceImageFormat: Equatable, Sendable {
  case heic, jpeg, png, other, unknown
}

/// EXIF values describing how to display the stored raster upright.
/// An unrecognized raw value produces nil, never an assumed upright image.
public enum ImageOrientation: Int, CaseIterable, Sendable {
  case up = 1
  case upMirrored = 2
  case down = 3
  case downMirrored = 4
  case leftMirrored = 5
  case right = 6
  case rightMirrored = 7
  case left = 8

  var swapsAxes: Bool {
    switch self {
    case .up, .upMirrored, .down, .downMirrored:
      false
    case .leftMirrored, .right, .rightMirrored, .left:
      true
    }
  }
}

public enum ImageContent: Equatable, Sendable {
  /// Exactly one still with no auxiliary images, gain maps or paired media.
  case singleStill
  case multipleImages, auxiliaryData, unknown
}

public enum ImageDynamicRange: Equatable, Sendable {
  case sdr, hdr, unknown
}

public enum ImageAlpha: Equatable, Sendable {
  case absent, present, unknown
}

public enum ImageColorSpace: Equatable, Sendable {
  case sRGB, displayP3, other, unknown
}

/// Inspected source facts for the fixed JPEG preset. All fields must be supplied.
/// Use nil or unknown for missing or conflicting facts.
public struct ImageConversionRequest: Equatable, Sendable {
  public let format: SourceImageFormat
  public let dimensions: PixelDimensions
  public let orientation: ImageOrientation?
  public let content: ImageContent
  public let dynamicRange: ImageDynamicRange
  public let bitsPerComponent: Int?
  public let alpha: ImageAlpha
  public let colorSpace: ImageColorSpace

  public init(
    format: SourceImageFormat,
    dimensions: PixelDimensions,
    orientation: ImageOrientation?,
    content: ImageContent,
    dynamicRange: ImageDynamicRange,
    bitsPerComponent: Int?,
    alpha: ImageAlpha,
    colorSpace: ImageColorSpace
  ) {
    self.format = format
    self.dimensions = dimensions
    self.orientation = orientation
    self.content = content
    self.dynamicRange = dynamicRange
    self.bitsPerComponent = bitsPerComponent
    self.alpha = alpha
    self.colorSpace = colorSpace
  }
}

/// Requirements for a new JPEG. The encoder must write fresh technical tags.
public struct JPEGOutputSpecification: Equatable, Sendable {
  public let dimensions: PixelDimensions
  public let orientation = ImageOrientation.up
  public let colorSpace = ImageColorSpace.sRGB
  public let bitsPerComponent = 8
  public let quality = 0.85
  public let copySourceMetadata = false
}

/// Instructions for a future encoder. No pixels or files are processed.
public struct ImageConversionPlan: Equatable, Sendable {
  /// Apply this transform to the stored pixels exactly once, including reflection.
  public let orientationToApply: ImageOrientation
  /// Convert from this space to the output space using color management.
  public let sourceColorSpace: ImageColorSpace
  public let output: JPEGOutputSpecification
}

public enum ImagePlanningError: Error, Equatable, Sendable {
  case unsupportedFormat(SourceImageFormat)
  case invalidDimensions
  case dimensionsExceedLimit
  case unknownOrientation
  case unsupportedContent(ImageContent)
  case unsupportedDynamicRange(ImageDynamicRange)
  case unsupportedBitDepth(Int?)
  case unsupportedAlpha(ImageAlpha)
  case unsupportedColorSpace(ImageColorSpace)
}
