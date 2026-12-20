/// Plans a single SDR HEIC still as an upright JPEG using only inspected facts.
public enum ImageConversionPlanner {
  private static let maximumSourceEdge = 16_384
  private static let maximumSourcePixels = 48_000_000
  private static let maximumOutputEdge = 2_048

  /// Returns the first failing policy check in a stable order.
  public static func plan(
    _ request: ImageConversionRequest
  ) -> Result<ImageConversionPlan, ImagePlanningError> {
    guard request.format == .heic else {
      return .failure(.unsupportedFormat(request.format))
    }

    let width = request.dimensions.width
    let height = request.dimensions.height
    guard width > 0, height > 0 else {
      return .failure(.invalidDimensions)
    }
    guard width <= maximumSourceEdge, height <= maximumSourceEdge,
      width <= maximumSourcePixels / height
    else {
      return .failure(.dimensionsExceedLimit)
    }
    guard let orientation = request.orientation else {
      return .failure(.unknownOrientation)
    }
    guard request.content == .singleStill else {
      return .failure(.unsupportedContent(request.content))
    }
    guard request.dynamicRange == .sdr else {
      return .failure(.unsupportedDynamicRange(request.dynamicRange))
    }
    guard request.bitsPerComponent == 8 else {
      return .failure(.unsupportedBitDepth(request.bitsPerComponent))
    }
    guard request.alpha == .absent else {
      return .failure(.unsupportedAlpha(request.alpha))
    }
    guard request.colorSpace == .sRGB || request.colorSpace == .displayP3 else {
      return .failure(.unsupportedColorSpace(request.colorSpace))
    }

    let upright =
      orientation.swapsAxes
      ? PixelDimensions(width: height, height: width)
      : request.dimensions
    return .success(
      ImageConversionPlan(
        orientationToApply: orientation,
        sourceColorSpace: request.colorSpace,
        output: JPEGOutputSpecification(dimensions: fittedDimensions(upright))
      ))
  }

  private static func fittedDimensions(_ size: PixelDimensions) -> PixelDimensions {
    let long = max(size.width, size.height)
    guard long > maximumOutputEdge else { return size }

    let short = min(size.width, size.height)
    // The source edge cap bounds the numerator even on a 32-bit Int.
    // Round to nearest, ties upward, then clamp the short edge to one pixel.
    let scaled = max(1, (short * maximumOutputEdge + long / 2) / long)
    return size.width >= size.height
      ? PixelDimensions(width: maximumOutputEdge, height: scaled)
      : PixelDimensions(width: scaled, height: maximumOutputEdge)
  }
}
