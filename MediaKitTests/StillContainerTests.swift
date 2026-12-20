import Foundation
import MediaKitCore
import XCTest

@testable import MediaKit

final class StillContainerTests: XCTestCase {
  private func sample() throws -> Data {
    try XCTUnwrap(Data(base64Encoded: SyntheticImage.heic))
  }

  private func replacing(_ box: String, at offset: Int, with value: UInt8) throws -> Data {
    var bytes = try sample()
    let location = try XCTUnwrap(bytes.range(of: Data(box.utf8)))
    bytes[location.upperBound + offset] = value
    return bytes
  }

  func testSingleStillWithExplicitSRGBAndRotation() throws {
    let source = try StillContainer(sample())
    XCTAssertEqual(source.color, .standard(.sRGB))
    XCTAssertEqual(source.orientation, .right)
    XCTAssertEqual(source.dimensions, PixelDimensions(width: 64, height: 32))
  }

  func testRotationAndMirrorProperties() throws {
    for (raw, expected) in [ImageOrientation.up, .left, .down, .right].enumerated() {
      let rotated = try replacing("irot", at: 0, with: UInt8(raw))
      XCTAssertEqual(try StillContainer(rotated).orientation, expected)
    }
    // ISO/IEC 23008-12:2022 §6.5.12 explicitly pairs imir 0 with EXIF 4 and 1 with 2.
    for (axis, expected) in [ImageOrientation.downMirrored, .upMirrored].enumerated() {
      var mirrored = try replacing("irot", at: 0, with: UInt8(axis))
      let kind = try XCTUnwrap(mirrored.range(of: Data("irot".utf8)))
      mirrored.replaceSubrange(kind, with: Data("imir".utf8))
      XCTAssertEqual(try StillContainer(mirrored).orientation, expected)
    }
  }

  func testEveryTruncatedPrefixIsRejected() throws {
    let bytes = try sample()
    for length in 0..<bytes.count {
      XCTAssertThrowsError(try StillContainer(bytes.prefix(length)), "Length \(length)")
    }
  }

  func testInvalidSizesAndUnassociatedPropertiesAreRejected() throws {
    for bytes in [
      try replacing("meta", at: -8, with: 255),
      try replacing("ispe", at: -5, with: 0),
      try replacing("iloc", at: 14, with: 255),
      try replacing("iloc", at: 21, with: 23),
      try replacing("ipma", at: 12, with: 1),
      try replacing("irot", at: 0, with: 4),
      try replacing("infe", at: 8, with: 0),
      try replacing("pixi", at: 4, with: 4),
    ] {
      XCTAssertThrowsError(try StillContainer(bytes))
    }
  }

  func testRejectsAdditionalMediaAndUnknownStructures() throws {
    for name in ["moov", "meta", "uuid"] {
      var bytes = try sample()
      bytes.append(contentsOf: [0, 0, 0, 8])
      bytes.append(contentsOf: name.utf8)
      XCTAssertThrowsError(try StillContainer(bytes))
    }
  }

  func testRejectsPQHLGAndUnspecifiedTransfer() throws {
    for transfer: UInt8 in [16, 18, 2] {
      let bytes = try replacing("nclx", at: 3, with: transfer)
      XCTAssertThrowsError(try StillContainer(bytes)) {
        XCTAssertEqual(
          $0 as? InspectionError,
          .rejected(.unsupportedDynamicRange(transfer == 2 ? .unknown : .hdr)))
      }
    }
  }

  func testColorPrimariesAndHighBitDepth() throws {
    let p3 = try replacing("nclx", at: 1, with: 12)
    XCTAssertEqual(try StillContainer(p3).color, .standard(.displayP3))
    XCTAssertThrowsError(try StillContainer(replacing("nclx", at: 1, with: 9)))
    XCTAssertThrowsError(try StillContainer(replacing("hvcC", at: 17, with: 250))) {
      XCTAssertEqual($0 as? InspectionError, .rejected(.unsupportedBitDepth(10)))
    }
  }
}

extension StillContainerTests {
  func testContainerTransformsMatchIndependentHEIFDecoders() throws {
    for large in [false, true] {
      let fixtures = ConversionFixtures.transforms + (large ? [] : ConversionFixtures.mirrorsOnly)
      for sample in fixtures {
        let file = try StillContainer(sample.fixture(large: large))
        XCTAssertEqual(file.orientation?.rawValue, sample.exif)
        XCTAssertNil(file.exifOrientation)
        XCTAssertEqual(file.dimensions.width, large ? 4096 : 128)
        XCTAssertEqual(file.dimensions.height, large ? 256 : 64)
      }
    }
  }

  func testRejectsReservedDuplicateAndMisorderedTransforms() throws {
    let original = try XCTUnwrap(Data(base64Encoded: ConversionFixtures.smallMirror))
    let turn = try XCTUnwrap(original.range(of: Data("irot".utf8)))
    let flip = try XCTUnwrap(original.range(of: Data("imir".utf8)))
    for (first, second) in [("irot", "irot"), ("imir", "imir"), ("imir", "irot")] {
      var data = original
      data.replaceSubrange(turn, with: first.utf8)
      data.replaceSubrange(flip, with: second.utf8)
      XCTAssertThrowsError(try StillContainer(data))
    }
    for value: UInt8 in [2, 128, 255] {
      var data = original
      data[flip.upperBound] = value
      XCTAssertThrowsError(try StillContainer(data))
    }
  }

  func testEmbeddedExifMustAgreeInEitherByteOrder() throws {
    for base64 in [ConversionFixtures.taggedBE, ConversionFixtures.taggedLE] {
      var data = try XCTUnwrap(Data(base64Encoded: base64))
      let file = try StillContainer(data)
      XCTAssertEqual(file.exifOrientation, .leftMirrored)
      XCTAssertEqual(file.orientation, .leftMirrored)
      let value = data.endIndex - (base64 == ConversionFixtures.taggedBE ? 7 : 8)
      for tag: UInt8 in [0, 1, 2, 4, 7, 9] {
        data[value] = tag
        XCTAssertThrowsError(try StillContainer(data)) {
          XCTAssertEqual($0 as? InspectionError, .rejected(.unknownOrientation))
        }
      }
    }
  }

  func testMalformedOrUnlinkedPrimaryExifIsRejected() throws {
    let original = try XCTUnwrap(Data(base64Encoded: ConversionFixtures.taggedBE))
    let tiff = try XCTUnwrap(original.range(of: Data([0x4d, 0x4d, 0, 42]))).lowerBound
    for index in [-4, 0, 3, 4, 7, 8, 13, 17] {
      var data = original
      data[tiff + index] = 255
      XCTAssertThrowsError(try StillContainer(data))
    }
    var unlinked = original
    let ref = try XCTUnwrap(unlinked.range(of: Data("cdsc".utf8)))
    unlinked[ref.upperBound + 5] = 2
    XCTAssertThrowsError(try StillContainer(unlinked))

    // Replace two existing IFD0 entries with the same valid orientation.
    var duplicate = try XCTUnwrap(Data(base64Encoded: ConversionFixtures.tagged))
    let start = try XCTUnwrap(duplicate.range(of: Data([0x4d, 0x4d, 0, 42]))).lowerBound + 10
    let upright = Data([1, 18, 0, 3, 0, 0, 0, 1, 0, 1, 0, 0])
    duplicate.replaceSubrange(start..<(start + 24), with: upright + upright)
    XCTAssertThrowsError(try StillContainer(duplicate)) {
      XCTAssertEqual($0 as? InspectionError, .rejected(.unknownOrientation))
    }
  }
}

extension StillContainerTests {
  func testBoundedReadPreservesOriginalAndSnapshotAcrossReplacement() throws {
    let files = FileManager.default
    let folder = files.temporaryDirectory.appendingPathComponent(
      UUID().uuidString, isDirectory: true)
    try files.createDirectory(at: folder, withIntermediateDirectories: false)
    defer { try? files.removeItem(at: folder) }
    let input = folder.appendingPathComponent("synthetic.heic")
    let initial = try XCTUnwrap(Data(base64Encoded: ConversionFixtures.taggedBE))
    try initial.write(to: input, options: .withoutOverwriting)
    try files.setAttributes([.posixPermissions: 0o444], ofItemAtPath: input.path)
    let before = try input.resourceValues(forKeys: [.contentModificationDateKey])
    for invalid in [0, initial.count - 1, initial.count + 1, Inspection.byteLimit + 1, Int.max] {
      XCTAssertThrowsError(try Inspection.readSnapshot(from: input, size: invalid))
    }
    let snapshot = try Inspection.readSnapshot(from: input, size: initial.count)
    XCTAssertEqual(snapshot, initial)
    XCTAssertEqual(try Data(contentsOf: input), initial)
    let after = try input.resourceValues(forKeys: [.contentModificationDateKey])
    XCTAssertEqual(after.contentModificationDate, before.contentModificationDate)
    var changed = initial
    changed[changed.endIndex - 7] = 7
    try changed.write(to: input, options: .atomic)
    XCTAssertEqual(try StillContainer(snapshot).orientation, .leftMirrored)
    XCTAssertThrowsError(
      try StillContainer(Inspection.readSnapshot(from: input, size: initial.count)))
    XCTAssertEqual(try Data(contentsOf: input), changed)
    XCTAssertEqual(try files.contentsOfDirectory(atPath: folder.path), ["synthetic.heic"])
  }
}
