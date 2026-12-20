import CoreGraphics
import Foundation
import ImageIO
import MediaKitCore
import XCTest

@testable import MediaKit

final class ImageInspectorTests: XCTestCase {
  func testRealHEICThroughImageIOAndPlanner() throws {
    let data = try XCTUnwrap(Data(base64Encoded: SyntheticImage.heic))
    let result = try ImageInspector.inspect(data: data)
    XCTAssertEqual(result.source.format, .heic)
    XCTAssertEqual(result.source.dimensions, PixelDimensions(width: 64, height: 32))
    XCTAssertEqual(result.source.orientation, .right)
    XCTAssertEqual(result.source.content, .singleStill)
    XCTAssertEqual(result.source.dynamicRange, .sdr)
    XCTAssertEqual(result.source.bitsPerComponent, 8)
    XCTAssertEqual(result.source.alpha, .absent)
    XCTAssertEqual(result.source.colorSpace, .sRGB)
    XCTAssertEqual(result.plan.output.dimensions, PixelDimensions(width: 32, height: 64))
    XCTAssertEqual(result.plan.orientationToApply, .right)
    XCTAssertFalse(result.plan.output.copySourceMetadata)
  }

  func testAllEXIFOrientationsIncludingReflections() throws {
    for raw in 1...8 {
      let orientation = try ImageInspector.readOrientation(
        [kCGImagePropertyOrientation: raw], transform: nil)
      XCTAssertEqual(orientation.rawValue, raw)
      let inspection = try Inspection(
        source: ImageConversionRequest(
          format: .heic, dimensions: PixelDimensions(width: 64, height: 32),
          orientation: orientation, content: .singleStill, dynamicRange: .sdr, bitsPerComponent: 8,
          alpha: .absent, colorSpace: .sRGB))
      XCTAssertEqual(inspection.plan.orientationToApply, orientation)
      XCTAssertEqual(inspection.plan.output.dimensions.width, raw > 4 ? 32 : 64)
      XCTAssertEqual(orientation.displayName.contains("mirrored"), [2, 4, 5, 7].contains(raw))
    }
  }

  func testMissingConflictingAndInvalidTagsFailClosed() {
    XCTAssertThrowsError(try ImageInspector.readOrientation([:], transform: nil))
    for bad in [0, 9, 2.5, true, "6", Double.infinity] as [Any] {
      XCTAssertThrowsError(
        try ImageInspector.readOrientation(
          [kCGImagePropertyOrientation: bad], transform: nil))
    }
    XCTAssertThrowsError(
      try ImageInspector.readOrientation(
        [kCGImagePropertyOrientation: 1], transform: .right))
    XCTAssertThrowsError(
      try ImageInspector.readOrientation(
        [
          kCGImagePropertyOrientation: 1,
          kCGImagePropertyTIFFDictionary: [kCGImagePropertyTIFFOrientation: 2],
        ],
        transform: nil))
  }

  func testRejectsTransparencyAndUnknownColor() throws {
    for value: CGImageAlphaInfo in [
      .first, .last, .alphaOnly, .premultipliedFirst, .premultipliedLast,
    ] {
      let alpha = ImageInspector.alpha(value)
      XCTAssertEqual(alpha, .present)
      XCTAssertThrowsError(
        try Inspection(
          source: ImageConversionRequest(
            format: .heic, dimensions: PixelDimensions(width: 8, height: 8), orientation: .up,
            content: .singleStill, dynamicRange: .sdr, bitsPerComponent: 8, alpha: alpha,
            colorSpace: .sRGB))
      ) {
        XCTAssertEqual($0 as? InspectionError, .rejected(.unsupportedAlpha(.present)))
      }
    }
    XCTAssertEqual(ImageInspector.alpha(.noneSkipLast), .absent)
    let p3 = try XCTUnwrap(CGColorSpace(name: CGColorSpace.displayP3))
    XCTAssertEqual(try ImageInspector.classify(.standard(.displayP3), raster: p3), .displayP3)
    XCTAssertThrowsError(try ImageInspector.classify(.standard(.sRGB), raster: p3))
    XCTAssertThrowsError(try ImageInspector.classify(.standard(.sRGB), raster: nil))
    XCTAssertThrowsError(
      try ImageInspector.classify(
        .standard(.sRGB), raster: CGColorSpace(name: CGColorSpace.extendedLinearSRGB)))
  }

  func testEmptyAndMultiImageSourcesAreRejected() {
    XCTAssertThrowsError(try ImageInspector.requireSingleImage(0)) {
      XCTAssertEqual($0 as? InspectionError, .malformed)
    }
    XCTAssertNoThrow(try ImageInspector.requireSingleImage(1))
    XCTAssertThrowsError(try ImageInspector.requireSingleImage(2)) {
      XCTAssertEqual($0 as? InspectionError, .rejected(.unsupportedContent(.multipleImages)))
    }
  }

  func testMalformedAndTruncatedFilesFail() throws {
    let bytes = try XCTUnwrap(Data(base64Encoded: SyntheticImage.heic))
    for input in [Data(), Data("HEIC".utf8), Data(bytes.dropLast(1))] {
      XCTAssertThrowsError(try ImageInspector.inspect(data: input))
    }
  }

  func testRejectsNonFileURLBeforeAccess() async throws {
    let url = try XCTUnwrap(URL(string: "https://example.invalid/test.heic"))
    do {
      _ = try await ImageInspector.inspect(url)
      XCTFail("Expected rejection")
    } catch {
      XCTAssertEqual(error as? InspectionError, .unavailable)
    }
  }

  func testReadOnlySelectionIgnoresSuffixAndPreservesSourceBytes() async throws {
    let files = FileManager.default
    let folder = files.temporaryDirectory.appendingPathComponent(
      UUID().uuidString, isDirectory: true)
    try files.createDirectory(at: folder, withIntermediateDirectories: false)
    defer { try? files.removeItem(at: folder) }
    for (name, image) in [("still.png", SyntheticImage.heic), ("wrong.heic", SyntheticImage.png)] {
      let data = try XCTUnwrap(Data(base64Encoded: image))
      let url = folder.appendingPathComponent(name)
      try data.write(to: url, options: .withoutOverwriting)
      try files.setAttributes([.posixPermissions: 0o444], ofItemAtPath: url.path)
      let before = try url.resourceValues(forKeys: [.contentModificationDateKey])
      do {
        let result = try await ImageInspector.inspect(url)
        XCTAssertEqual(name, "still.png")
        XCTAssertEqual(result.plan.orientationToApply, .right)
      } catch {
        XCTAssertEqual(name, "wrong.heic")
        XCTAssertEqual(error as? InspectionError, .rejected(.unsupportedFormat(.png)))
      }
      XCTAssertEqual(try Data(contentsOf: url), data)
      let after = try url.resourceValues(forKeys: [.contentModificationDateKey])
      XCTAssertEqual(after.contentModificationDate, before.contentModificationDate)
    }
    XCTAssertEqual(
      try files.contentsOfDirectory(atPath: folder.path).sorted(), ["still.png", "wrong.heic"])
  }
}
