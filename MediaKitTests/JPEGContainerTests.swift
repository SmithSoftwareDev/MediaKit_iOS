import Foundation
import XCTest

@testable import MediaKit

final class JPEGContainerTests: XCTestCase {
  // Structural test data only. Full decoding is exercised by the Apple-platform tests.
  private let profile = Data("test-profile".utf8)
  private let scan = Data([
    0xff, 0xc0, 0, 17, 8, 0, 1, 0, 1, 3, 1, 17, 0, 2, 17, 1, 3, 17, 1,
    0xff, 0xda, 0, 12, 3, 1, 0, 2, 17, 3, 17, 0, 63, 0,
    0x20, 0xff, 0, 0x18, 0xff, 0xd9,
  ])

  func testStripsAPPAndCommentMarkersAndRejectsReinsertion() throws {
    let soi = Data([0xff, 0xd8])
    let clean = try JPEGContainer.sanitized(soi + scan, profile: profile)
    for marker: UInt8 in [0xe0, 0xe1, 0xe2, 0xed, 0xee, 0xef, 0xfe] {
      let tag = Data([0xff, marker, 0, 6]) + Data("test".utf8)
      let encoded = try JPEGContainer.sanitized(soi + tag + scan, profile: profile)
      XCTAssertEqual(encoded, clean)
      XCTAssertNoThrow(try JPEGContainer.verify(encoded, profile: profile))
      let altered = clean.dropLast(scan.count) + tag + scan
      XCTAssertThrowsError(try JPEGContainer.verify(altered, profile: profile))
    }
  }

  func testRejectsTruncationSecondImagesUnexpectedMarkersAndProfileMismatch() throws {
    let clean = try JPEGContainer.sanitized(Data([0xff, 0xd8]) + scan, profile: profile)
    for length in 0..<clean.count {
      XCTAssertThrowsError(try JPEGContainer.verify(clean.prefix(length), profile: profile))
    }
    XCTAssertThrowsError(try JPEGContainer.verify(clean + clean, profile: profile))
    XCTAssertThrowsError(try JPEGContainer.verify(clean, profile: Data("different".utf8)))
    let invalid = clean.dropLast(2) + Data([0xff, 0xe1, 0, 2, 0xff, 0xd9])
    XCTAssertThrowsError(try JPEGContainer.verify(invalid, profile: profile))
    for size: UInt8 in [0, 1, 255] {
      let malformed = Data([0xff, 0xd8, 0xff, 0xe1, 0, size]) + scan
      XCTAssertThrowsError(try JPEGContainer.sanitized(malformed, profile: profile))
    }
  }

  func testSyntheticHEICFixturesPassTheUnchangedContainerPolicy() throws {
    for base64 in [
      ConversionFixtures.corners, ConversionFixtures.square, ConversionFixtures.wide,
      ConversionFixtures.thin, ConversionFixtures.tagged, ConversionFixtures.p3,
    ] {
      let bytes = try XCTUnwrap(Data(base64Encoded: base64))
      let facts = try StillContainer(bytes)
      XCTAssertEqual(facts.color, .standard(base64 == ConversionFixtures.p3 ? .displayP3 : .sRGB))
      XCTAssertEqual(facts.orientation, .up)
    }
  }
}

extension JPEGContainerTests {
  func testInvalidFrameSizeAndNonBaselineScanFailBeforeDecoding() throws {
    let good = try JPEGContainer.sanitized(Data([0xff, 0xd8]) + scan, profile: profile)
    let frame = try XCTUnwrap(good.range(of: Data([0xff, 0xc0]))).lowerBound
    let start = try XCTUnwrap(good.range(of: Data([0xff, 0xda]))).lowerBound
    let mutations: [(Int, UInt8)] = [
      (frame + 6, 0), (frame + 8, 0), (frame + 5, 8), (frame + 7, 8),
      (start + 4, 1), (start + 11, 1), (start + 12, 62), (start + 13, 1),
    ]
    for (index, value) in mutations {
      var changed = good
      changed[index] = value
      XCTAssertThrowsError(try JPEGContainer.verify(changed, profile: profile))
      XCTAssertThrowsError(try JPEGContainer.sanitized(changed, profile: profile))
    }
  }
}
