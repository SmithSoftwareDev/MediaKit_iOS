import MediaKitCore
import XCTest

final class ImageConversionPlannerTests: XCTestCase {
  func testLandscapeHEICProducesUprightJPEG() throws {
    let plan = try ImageConversionPlanner.plan(request()).get()
    XCTAssertEqual(plan.output.dimensions, PixelDimensions(width: 2_048, height: 1_536))
    XCTAssertEqual(plan.orientationToApply, .up)
    XCTAssertEqual(plan.sourceColorSpace, .sRGB)
    XCTAssertEqual(plan.output.orientation, .up)
    XCTAssertEqual(plan.output.colorSpace, .sRGB)
    XCTAssertEqual(plan.output.bitsPerComponent, 8)
    XCTAssertEqual(plan.output.quality, 0.85)
    XCTAssertFalse(plan.output.copySourceMetadata)
  }

  func testDisplayP3RequiresConversionToSRGB() throws {
    let plan = try ImageConversionPlanner.plan(request(colorSpace: .displayP3)).get()
    XCTAssertEqual(plan.sourceColorSpace, .displayP3)
    XCTAssertEqual(plan.output.colorSpace, .sRGB)
  }

  func testPortraitAndSquare() throws {
    try checkSize(3_024, 4_032, expected: (1_536, 2_048))
    try checkSize(4_096, 4_096, expected: (2_048, 2_048))
    try checkSize(1, 1, expected: (1, 1))
  }

  func testSmallImagesNeverUpscale() throws {
    try checkSize(640, 480, expected: (640, 480))
    try checkSize(480, 640, expected: (480, 640))
    try checkSize(2_047, 2_047, expected: (2_047, 2_047))
  }

  func testExactLongEdgeIsUnchanged() throws {
    try checkSize(2_048, 913, expected: (2_048, 913))
    try checkSize(913, 2_048, expected: (913, 2_048))
    try checkSize(2_048, 2_048, expected: (2_048, 2_048))
  }

  func testEveryEXIFValueRetainsItsTransformAndUsesDisplayAxes() throws {
    let landscape = PixelDimensions(width: 2_048, height: 1_536)
    let portrait = PixelDimensions(width: 1_536, height: 2_048)
    let cases: [(Int, ImageOrientation, PixelDimensions)] = [
      (1, .up, landscape),
      (2, .upMirrored, landscape),
      (3, .down, landscape),
      (4, .downMirrored, landscape),
      (5, .leftMirrored, portrait),
      (6, .right, portrait),
      (7, .rightMirrored, portrait),
      (8, .left, portrait),
    ]
    XCTAssertEqual(cases.count, ImageOrientation.allCases.count)
    for (value, expected, size) in cases {
      let orientation = ImageOrientation(rawValue: value)
      let plan = try ImageConversionPlanner.plan(request(orientation: orientation)).get()
      XCTAssertEqual(plan.orientationToApply, expected, "EXIF \(value)")
      XCTAssertEqual(plan.output.dimensions, size, "EXIF \(value)")
      XCTAssertEqual(plan.output.orientation, .up, "EXIF \(value)")
    }
  }

  func testRotatedSmallPortraitUsesUprightDimensionsWithoutScaling() throws {
    let input = request(width: 480, height: 640, orientation: .rightMirrored)
    let plan = try ImageConversionPlanner.plan(input).get()
    XCTAssertEqual(plan.output.dimensions, PixelDimensions(width: 640, height: 480))
    XCTAssertEqual(plan.orientationToApply, .rightMirrored)
  }

  func testRoundingBelowAtAndAboveHalfAPixel() throws {
    // The exact short edges are 512.25, 512.5 and 512.75 respectively.
    try checkSize(8_192, 2_049, expected: (2_048, 512))
    try checkSize(8_192, 2_050, expected: (2_048, 513))
    try checkSize(2_051, 8_192, expected: (513, 2_048))
    try checkSize(2_049, 1_024, expected: (2_048, 1_024))
    try checkSize(2_049, 1_025, expected: (2_048, 1_024))
  }

  func testExtremeAspectRatiosKeepOnePixel() throws {
    try checkSize(1, 16_384, expected: (1, 2_048))
    try checkSize(16_384, 1, expected: (2_048, 1))
    try checkSize(1, 2_048, expected: (1, 2_048))
  }

  func testAspectRatioErrorAcrossAllPermittedLongEdges() throws {
    for long in 1...16_384 {
      let largestShort = min(long, 48_000_000 / long)
      for short in [1, (largestShort + 1) / 2, largestShort] {
        let input = request(width: long, height: short)
        let size = try ImageConversionPlanner.plan(input).get().output.dimensions
        XCTAssertEqual(size.width, min(long, 2_048))
        XCTAssertTrue((1...short).contains(size.height))
        // Compare rational lengths without reproducing the planner's rounding formula.
        let ideal = Double(short) * Double(size.width) / Double(long)
        XCTAssertLessThanOrEqual(abs(Double(size.height) - max(1, ideal)), 0.5)
      }
    }
  }

  func testExactPixelBudgetIsAllowed() throws {
    try checkSize(8_000, 6_000, expected: (2_048, 1_536))
    try checkSize(6_000, 8_000, expected: (1_536, 2_048))
  }

  func testPixelAndEdgeLimitsAreIndependent() {
    for (width, height) in [(8_000, 6_001), (6_001, 8_000), (16_385, 1), (1, 16_385)] {
      reject(request(width: width, height: height), .dimensionsExceedLimit)
    }
  }

  func testNonpositiveDimensionsAreInvalid() {
    for value in [0, -1, Int.min] {
      reject(request(width: value), .invalidDimensions)
      reject(request(height: value), .invalidDimensions)
    }
    reject(request(width: Int.max, height: Int.min), .invalidDimensions)
  }

  func testExtremeDimensionsDoNotOverflow() {
    reject(request(width: Int.max, height: Int.max), .dimensionsExceedLimit)
    reject(request(width: Int.max, height: 1), .dimensionsExceedLimit)
    reject(request(width: 1, height: Int.max), .dimensionsExceedLimit)
  }

  func testUnsupportedAndUnknownFormats() {
    for format in [SourceImageFormat.jpeg, .png, .other, .unknown] {
      reject(request(format: format), .unsupportedFormat(format))
    }
  }

  func testMissingOrInvalidOrientation() {
    reject(request(orientation: nil), .unknownOrientation)
    for value in [Int.min, 0, 9, Int.max] {
      reject(request(orientation: ImageOrientation(rawValue: value)), .unknownOrientation)
    }
  }

  func testMultipleAuxiliaryAndUnverifiedImages() {
    for content in [ImageContent.multipleImages, .auxiliaryData, .unknown] {
      reject(request(content: content), .unsupportedContent(content))
    }
  }

  func testHDRAndUnknownDynamicRange() {
    reject(request(dynamicRange: .hdr), .unsupportedDynamicRange(.hdr))
    reject(request(dynamicRange: .unknown), .unsupportedDynamicRange(.unknown))
  }

  func testUnsupportedAndMissingBitDepth() {
    for depth: Int? in [nil, -1, 0, 1, 10, 12, 16, Int.max] {
      reject(request(bitsPerComponent: depth), .unsupportedBitDepth(depth))
    }
  }

  func testAlphaAndUnknownOpacity() {
    reject(request(alpha: .present), .unsupportedAlpha(.present))
    reject(request(alpha: .unknown), .unsupportedAlpha(.unknown))
  }

  func testUnrecognizedAndMissingColorSpaces() {
    reject(request(colorSpace: .other), .unsupportedColorSpace(.other))
    reject(request(colorSpace: .unknown), .unsupportedColorSpace(.unknown))
  }

  func testFirstFailureIsStableWhenMultipleChecksFail() {
    reject(request(format: .png, width: 0), .unsupportedFormat(.png))
    reject(request(width: -1, orientation: nil), .invalidDimensions)
    reject(request(width: Int.max, orientation: nil), .dimensionsExceedLimit)
    reject(request(orientation: nil, content: .unknown), .unknownOrientation)
    reject(
      request(content: .auxiliaryData, dynamicRange: .hdr), .unsupportedContent(.auxiliaryData))
    reject(request(dynamicRange: .hdr, bitsPerComponent: 10), .unsupportedDynamicRange(.hdr))
    reject(request(bitsPerComponent: nil, alpha: .present), .unsupportedBitDepth(nil))
    reject(request(alpha: .unknown, colorSpace: .unknown), .unsupportedAlpha(.unknown))
  }

  private func request(
    format: SourceImageFormat = .heic,
    width: Int = 4_032,
    height: Int = 3_024,
    orientation: ImageOrientation? = .up,
    content: ImageContent = .singleStill,
    dynamicRange: ImageDynamicRange = .sdr,
    bitsPerComponent: Int? = 8,
    alpha: ImageAlpha = .absent,
    colorSpace: ImageColorSpace = .sRGB
  ) -> ImageConversionRequest {
    ImageConversionRequest(
      format: format,
      dimensions: PixelDimensions(width: width, height: height),
      orientation: orientation,
      content: content,
      dynamicRange: dynamicRange,
      bitsPerComponent: bitsPerComponent,
      alpha: alpha,
      colorSpace: colorSpace
    )
  }

  private func checkSize(
    _ width: Int, _ height: Int, expected: (Int, Int),
    file: StaticString = #filePath, line: UInt = #line
  ) throws {
    let plan = try ImageConversionPlanner.plan(request(width: width, height: height)).get()
    let size = PixelDimensions(width: expected.0, height: expected.1)
    XCTAssertEqual(plan.output.dimensions, size, file: file, line: line)
  }

  private func reject(
    _ input: ImageConversionRequest, _ error: ImagePlanningError,
    file: StaticString = #filePath, line: UInt = #line
  ) {
    XCTAssertEqual(ImageConversionPlanner.plan(input), .failure(error), file: file, line: line)
  }
}
