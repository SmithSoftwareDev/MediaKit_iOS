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
    for (axis, expected) in [ImageOrientation.upMirrored, .downMirrored].enumerated() {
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
