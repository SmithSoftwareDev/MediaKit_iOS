import CoreGraphics
import Foundation
import ImageIO
import MediaKitCore
import UniformTypeIdentifiers
import XCTest

@testable import MediaKit

final class JPEGConversionTests: XCTestCase {
  private func input(_ value: String) throws -> Inspection {
    try ImageInspector.inspect(data: XCTUnwrap(Data(base64Encoded: value)))
  }

  private func reopen(_ output: JPEGOutput) throws -> CGImage {
    let source = try XCTUnwrap(CGImageSourceCreateWithData(output.bytes as CFData, nil))
    let type = try XCTUnwrap(CGImageSourceGetType(source))
    XCTAssertEqual(type as String, UTType.jpeg.identifier)
    XCTAssertEqual(CGImageSourceGetCount(source), 1)
    let image = try XCTUnwrap(
      CGImageSourceCreateImageAtIndex(
        source, 0, [kCGImageSourceShouldCacheImmediately: true] as CFDictionary))
    XCTAssertEqual(CGImageSourceGetStatusAtIndex(source, 0), .statusComplete)
    XCTAssertEqual(image.width, output.dimensions.width)
    XCTAssertEqual(image.height, output.dimensions.height)
    XCTAssertEqual(image.bitsPerComponent, 8)
    XCTAssertTrue([CGImageAlphaInfo.none, .noneSkipFirst, .noneSkipLast].contains(image.alphaInfo))
    let color = try XCTUnwrap(image.colorSpace)
    let sRGB = try XCTUnwrap(CGColorSpace(name: CGColorSpace.sRGB))
    XCTAssertTrue(color.name == CGColorSpace.sRGB || CFEqual(color, sRGB))
    let tags = try XCTUnwrap(CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any])
    // With no orientation tag readers display the stored upright raster.
    XCTAssertNil(tags[kCGImagePropertyOrientation])
    XCTAssertNil(tags[kCGImagePropertyGPSDictionary])
    XCTAssertNil(tags[kCGImagePropertyExifDictionary])
    XCTAssertNil(tags[kCGImagePropertyTIFFDictionary])
    return image
  }

  // Sample well inside each quadrant to tolerate chroma subsampling and JPEG loss.
  private func quadrants(_ image: CGImage) throws -> String {
    let w = image.width
    let h = image.height
    let space = try XCTUnwrap(CGColorSpace(name: CGColorSpace.sRGB))
    let context = try XCTUnwrap(
      CGContext(
        data: nil, width: w, height: h, bitsPerComponent: 8, bytesPerRow: 4 * w, space: space,
        bitmapInfo: CGBitmapInfo.byteOrder32Big.rawValue | CGImageAlphaInfo.noneSkipLast.rawValue))
    context.draw(image, in: CGRect(x: 0, y: 0, width: CGFloat(w), height: CGFloat(h)))
    let bytes = try XCTUnwrap(context.data).assumingMemoryBound(to: UInt8.self)
    var signature = ""
    for y in [h / 4, h * 3 / 4] {
      for x in [w / 4, w * 3 / 4] {
        let i = 4 * (y * w + x)
        switch (bytes[i] > 150, bytes[i + 1] > 150, bytes[i + 2] > 150) {
        case (true, false, false): signature += "R"
        case (false, true, false): signature += "G"
        case (false, false, true): signature += "B"
        case (true, true, false): signature += "Y"
        default: signature += "?"
        }
      }
    }
    return signature
  }

  func testAllEightTransformsSurviveJPEGReopening() throws {
    let selection = try input(ConversionFixtures.corners)
    let source = try XCTUnwrap(CGImageSourceCreateWithData(selection.snapshot as CFData, nil))
    let raster = try XCTUnwrap(CGImageSourceCreateImageAtIndex(source, 0, nil))
    XCTAssertEqual(try quadrants(raster), "RGBY")
    let signatures = ["RGBY", "GRYB", "YBGR", "BYRG", "RBGY", "BRYG", "YGBR", "GYRB"]
    for orientation in ImageOrientation.allCases {
      let facts = ImageConversionRequest(
        format: .heic, dimensions: selection.source.dimensions, orientation: orientation,
        content: .singleStill, dynamicRange: .sdr, bitsPerComponent: 8, alpha: .absent,
        colorSpace: .sRGB)
      let plan = try ImageConversionPlanner.plan(facts).get()
      let upright = try JPEGConverter.draw(raster, plan: plan)
      let output = try JPEGConverter.finish(upright, plan: plan)
      let image = try reopen(output)
      XCTAssertEqual(image.width, orientation.rawValue < 5 ? 128 : 64)
      XCTAssertEqual(image.height, orientation.rawValue < 5 ? 64 : 128)
      XCTAssertEqual(try quadrants(image), signatures[orientation.rawValue - 1], "\(orientation)")
    }
  }

  func testRotatedPrimaryIsTransformedExactlyOnce() throws {
    var bytes = try XCTUnwrap(Data(base64Encoded: ConversionFixtures.corners))
    let rotation = try XCTUnwrap(bytes.range(of: Data("irot".utf8)))
    bytes[rotation.upperBound] = 3
    let selection = try ImageInspector.inspect(data: bytes)
    XCTAssertEqual(selection.plan.orientationToApply, .right)
    let output = try JPEGConverter.convert(selection)
    XCTAssertEqual(output.dimensions, PixelDimensions(width: 64, height: 128))
    XCTAssertEqual(try quadrants(reopen(output)), "BRYG")
  }

  func testRealConversionsRespectDimensionsAndNeverUpscale() throws {
    for (fixture, width, height) in [
      (SyntheticImage.heic, 32, 64), (ConversionFixtures.corners, 128, 64),
      (ConversionFixtures.square, 64, 64), (ConversionFixtures.wide, 2048, 32),
      (ConversionFixtures.thin, 2048, 8),
    ] {
      let selection = try input(fixture)
      let output = try JPEGConverter.convert(selection)
      XCTAssertEqual(output.dimensions, selection.plan.output.dimensions)
      XCTAssertEqual(output.dimensions, PixelDimensions(width: width, height: height))
      _ = try reopen(output)
    }
  }

  func testLargePortraitIsResizedOnStoredAxesAndRotated() throws {
    var bytes = try XCTUnwrap(Data(base64Encoded: ConversionFixtures.wide))
    let rotation = try XCTUnwrap(bytes.range(of: Data("irot".utf8)))
    bytes[rotation.upperBound] = 1
    let selection = try ImageInspector.inspect(data: bytes)
    let output = try JPEGConverter.convert(selection)
    XCTAssertEqual(output.dimensions, PixelDimensions(width: 32, height: 2048))
    _ = try reopen(output)
  }

  @MainActor
  func testModelPublishesOnlyVerifiedBytesAndDiscardsTheResult() async throws {
    let selection = try input(SyntheticImage.heic)
    let model = InspectionModel { _ in selection }
    await model.select(.success([URL(fileURLWithPath: "disposable.heic")]))
    await model.convert(using: JPEGConverter.convert)
    guard case .ready(let output) = model.state else {
      XCTFail("Expected a verified JPEG")
      return
    }
    _ = try reopen(output)
    XCTAssertFalse(model.busy)
    model.clear()
    XCTAssertEqual(model.state, .empty)
    await model.convert { _ in
      XCTFail("Discard must release the selection and disable conversion")
      throw ConversionError.invalidSource
    }
  }

  func testDisplayP3ProducesAnSRGBJPEG() throws {
    let selection = try input(ConversionFixtures.p3)
    XCTAssertEqual(selection.source.colorSpace, .displayP3)
    let output = try JPEGConverter.convert(selection)
    XCTAssertEqual(try quadrants(reopen(output)), "RGBY")
  }

  func testArtistGPSAndInjectedMetadataAreRemovedOrRejected() throws {
    let selection = try input(ConversionFixtures.tagged)
    let artist = Data("MediaKitSyntheticArtist".utf8)
    XCTAssertNotNil(selection.snapshot.range(of: artist))
    let output = try JPEGConverter.convert(selection)
    _ = try reopen(output)
    for text in ["MediaKitSyntheticArtist", "Exif\0\0", "http://ns.adobe.com/xap", "Photoshop 3.0"]
    {
      XCTAssertNil(output.bytes.range(of: Data(text.utf8)))
    }
    var injected = output.bytes
    let xmp = Data("http://ns.adobe.com/xap/1.0/\0Synthetic".utf8)
    injected.insert(contentsOf: Data([0xff, 0xe1, 0, UInt8(xmp.count + 2)]) + xmp, at: 2)
    XCTAssertThrowsError(try JPEGConverter.validate(injected, expected: output.dimensions))
    XCTAssertThrowsError(
      try JPEGConverter.validate(output.bytes.dropLast(), expected: output.dimensions))
    XCTAssertThrowsError(
      try JPEGConverter.validate(output.bytes, expected: PixelDimensions(width: 1, height: 1)))
  }

  func testInvalidBytesAndStalePlansCannotReachEncoding() throws {
    let preview = try input(ConversionFixtures.corners)
    for replacement in [
      Data(), try XCTUnwrap(Data(base64Encoded: SyntheticImage.png)),
      try XCTUnwrap(Data(base64Encoded: ConversionFixtures.square)),
    ] {
      let stale = try Inspection(source: preview.source, snapshot: replacement)
      XCTAssertThrowsError(
        try JPEGConverter.makeOutput(stale) { _, _ in
          XCTFail("Invalid selection reached the encoder")
          return Data()
        }
      ) {
        XCTAssertEqual($0 as? ConversionError, .invalidSource)
      }
    }
  }

  func testFailedEncoderAndInvalidOutputAreNeverPublished() throws {
    let preview = try input(ConversionFixtures.corners)
    XCTAssertThrowsError(
      try JPEGConverter.makeOutput(preview) { _, quality in
        XCTAssertEqual(quality, 0.85)
        throw ConversionError.encode
      }
    ) {
      XCTAssertEqual($0 as? ConversionError, .encode)
    }
    XCTAssertThrowsError(try JPEGConverter.makeOutput(preview) { _, _ in Data([0xff, 0xd8]) }) {
      XCTAssertEqual($0 as? ConversionError, .validation)
    }
  }

  func testProviderReplacementCannotChangeThePreviewOrItsExport() async throws {
    let files = FileManager.default
    let folder = files.temporaryDirectory.appendingPathComponent(
      UUID().uuidString, isDirectory: true)
    try files.createDirectory(at: folder, withIntermediateDirectories: false)
    defer { try? files.removeItem(at: folder) }
    let url = folder.appendingPathComponent("original.heic")
    let original = try XCTUnwrap(Data(base64Encoded: ConversionFixtures.corners))
    try original.write(to: url, options: .withoutOverwriting)
    let selection = try await ImageInspector.inspect(url)
    let first = try JPEGConverter.convert(selection)
    XCTAssertEqual(try Data(contentsOf: url), original)

    // Simulate a provider replacing its own disposable file after the read.
    let replacement = try XCTUnwrap(Data(base64Encoded: ConversionFixtures.square))
    try replacement.write(to: url, options: .atomic)
    let second = try JPEGConverter.convert(selection)
    XCTAssertEqual(try quadrants(reopen(second)), "RGBY")
    XCTAssertEqual(try Data(contentsOf: url), replacement)
    XCTAssertNotEqual(first.name, second.name)
    XCTAssertEqual(try files.contentsOfDirectory(atPath: folder.path), ["original.heic"])

    let existing = folder.appendingPathComponent(first.name + ".jpg")
    try Data("occupied".utf8).write(to: existing, options: .withoutOverwriting)
    let copy = try XCTUnwrap(JPEGDocument(second).wrapper().regularFileContents)
    let output = folder.appendingPathComponent(second.name + ".jpg")
    try copy.write(to: output, options: .withoutOverwriting)
    XCTAssertEqual(try Data(contentsOf: existing), Data("occupied".utf8))
    XCTAssertEqual(try Data(contentsOf: output), second.bytes)
    XCTAssertEqual(try Data(contentsOf: url), replacement)
    XCTAssertEqual(try files.contentsOfDirectory(atPath: folder.path).count, 3)
  }
}

extension JPEGConversionTests {
  // Check the stored raster, the plan, then the displayed pixels of a newly
  // reopened JPEG. A reflected full-size image can have the right dimensions
  // even when the reflection has accidentally been applied twice.
  private func checkTransform(_ fixture: ConversionFixtures.Transform, large: Bool) throws {
    let bytes = try fixture.fixture(large: large)
    let source = try XCTUnwrap(CGImageSourceCreateWithData(bytes as CFData, nil))
    let tags = try XCTUnwrap(CGImageSourceCopyPropertiesAtIndex(source, 0, nil) as? [CFString: Any])
    let reported = ImageInspector.integer(tags[kCGImagePropertyOrientation])
    let raw = try XCTUnwrap(CGImageSourceCreateImageAtIndex(source, 0, nil))
    let stored = try quadrants(raw)
    var thumbnail = "none"
    if large {
      let options: [CFString: Any] = [
        kCGImageSourceCreateThumbnailFromImageAlways: true,
        kCGImageSourceCreateThumbnailWithTransform: false,
        kCGImageSourceThumbnailMaxPixelSize: 2064,
      ]
      let scaled = try XCTUnwrap(
        CGImageSourceCreateThumbnailAtIndex(source, 0, options as CFDictionary))
      thumbnail = try quadrants(scaled)
      XCTAssertTrue((2048...2064).contains(scaled.width))
      XCTAssertEqual(thumbnail, "RGBY")
    }
    let turn = fixture.rotation.map(Int.init) ?? -1
    let axis = fixture.mirror.map(Int.init) ?? -1
    // Only controlled numeric properties and four synthetic color classifications.
    print("MKGeometry r=\(turn) m=\(axis) tag=\(reported ?? -1) raw=\(stored) thumb=\(thumbnail)")
    XCTAssertEqual(stored, "RGBY")
    if let reported { XCTAssertEqual(reported, fixture.exif) }
    let inspected = try ImageInspector.inspect(data: bytes)
    XCTAssertEqual(try XCTUnwrap(inspected.source.orientation).rawValue, fixture.exif)
    XCTAssertEqual(inspected.plan.orientationToApply.rawValue, fixture.exif)
    let long = large ? 2048 : 128
    let short = large ? 128 : 64
    let expected = PixelDimensions(
      width: fixture.exif >= 5 ? short : long, height: fixture.exif >= 5 ? long : short)
    XCTAssertEqual(inspected.plan.output.dimensions, expected)
    let output = try JPEGConverter.convert(inspected)
    XCTAssertEqual(output.dimensions, expected)
    XCTAssertEqual(try quadrants(reopen(output)), fixture.pixels)
    XCTAssertEqual(inspected.snapshot, bytes)
  }

  func testFullSizeHEIFTransformsFromContainerThroughJPEG() {
    for sample in ConversionFixtures.transforms + ConversionFixtures.mirrorsOnly {
      XCTAssertNoThrow(try checkTransform(sample, large: false))
    }
  }

  func testResizedHEIFTransformsFromThumbnailThroughJPEG() {
    for sample in ConversionFixtures.transforms {
      XCTAssertNoThrow(try checkTransform(sample, large: true))
    }
  }

  func testMatchingEmbeddedExifAppliesOnceAndConflictStopsInspection() throws {
    for value in [ConversionFixtures.taggedBE, ConversionFixtures.taggedLE] {
      let selection = try input(value)
      XCTAssertEqual(selection.plan.orientationToApply, .leftMirrored)
      XCTAssertEqual(try quadrants(reopen(JPEGConverter.convert(selection))), "RBGY")
    }
    var conflicting = try XCTUnwrap(Data(base64Encoded: ConversionFixtures.taggedBE))
    conflicting[conflicting.endIndex - 7] = 7
    XCTAssertThrowsError(try ImageInspector.inspect(data: conflicting)) {
      XCTAssertEqual($0 as? InspectionError, .rejected(.unknownOrientation))
    }
  }

  func testReadAtSnapshotLimitAndRejectOneExtraByte() throws {
    var bytes = try XCTUnwrap(Data(base64Encoded: ConversionFixtures.largeMirror))
    let padding = ImageInspector.byteLimit - bytes.count
    var size = UInt32(padding).bigEndian
    withUnsafeBytes(of: &size) { bytes.append(contentsOf: $0) }
    bytes.append(contentsOf: "free".utf8)
    bytes.append(Data(count: padding - 8))
    XCTAssertEqual(bytes.count, 32 * 1024 * 1024)
    let selection = try ImageInspector.inspect(data: bytes)
    let output = try JPEGConverter.convert(selection)
    XCTAssertEqual(try quadrants(reopen(output)), "BYRG")
    XCTAssertEqual(selection.snapshot, bytes)
    bytes.append(0)
    XCTAssertThrowsError(try ImageInspector.inspect(data: bytes)) {
      XCTAssertEqual($0 as? InspectionError, .tooLarge)
    }
  }

  func testTwoLocalDocumentWritesReopenAndPreserveReadOnlyOriginal() async throws {
    let files = FileManager.default
    let folder = files.temporaryDirectory.appendingPathComponent(
      UUID().uuidString, isDirectory: true)
    try files.createDirectory(at: folder, withIntermediateDirectories: false)
    defer { try? files.removeItem(at: folder) }
    let url = folder.appendingPathComponent("source.heic")
    let original = try XCTUnwrap(Data(base64Encoded: ConversionFixtures.taggedBE))
    try original.write(to: url, options: .withoutOverwriting)
    try files.setAttributes([.posixPermissions: 0o444], ofItemAtPath: url.path)
    let modified = try url.resourceValues(forKeys: [.contentModificationDateKey])
      .contentModificationDate
    let selection = try await ImageInspector.inspect(url)
    let output = try JPEGConverter.convert(selection)
    let names = [output.name, JPEGOutput.newName()]
    XCTAssertEqual(Set(names).count, 2)
    for name in names {
      let destination = folder.appendingPathComponent(name + ".jpg")
      XCTAssertFalse(files.fileExists(atPath: destination.path))
      try JPEGDocument(output).wrapper().write(
        to: destination, options: .atomic, originalContentsURL: nil)
      let saved = try Data(contentsOf: destination)
      XCTAssertEqual(saved, output.bytes)
      XCTAssertEqual(
        try quadrants(reopen(JPEGOutput(bytes: saved, dimensions: output.dimensions))), "RBGY")
      XCTAssertEqual(try Data(contentsOf: url), original)
      XCTAssertEqual(
        try url.resourceValues(forKeys: [.contentModificationDateKey]).contentModificationDate,
        modified)
    }
    XCTAssertEqual(try files.contentsOfDirectory(atPath: folder.path).count, 3)
  }
}
