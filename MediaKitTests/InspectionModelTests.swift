import Foundation
import MediaKitCore
import XCTest

@testable import MediaKit

final class InspectionModelTests: XCTestCase {
  private func preview() throws -> Inspection {
    try Inspection(
      source: ImageConversionRequest(
        format: .heic, dimensions: PixelDimensions(width: 4032, height: 3024),
        orientation: .rightMirrored, content: .singleStill, dynamicRange: .sdr,
        bitsPerComponent: 8, alpha: .absent, colorSpace: .displayP3))
  }

  @MainActor
  func testSelectionPlansOnceAndCancellationKeepsPreview() async throws {
    let url = URL(fileURLWithPath: "synthetic.heic")
    let image = try preview()
    var calls: [URL] = []
    let model = InspectionModel {
      calls.append($0)
      return image
    }
    await model.select(.success([]))
    XCTAssertEqual(model.state, .empty)
    await model.select(.success([url]))
    XCTAssertEqual(model.state, .preview(image))
    XCTAssertEqual(image.plan.orientationToApply, .rightMirrored)
    XCTAssertEqual(image.plan.output.dimensions, PixelDimensions(width: 1536, height: 2048))
    await model.select(.failure(CocoaError(.userCancelled)))
    await model.select(.failure(CancellationError()))
    await model.select(.success([]))
    XCTAssertEqual(model.state, .preview(image))
    XCTAssertEqual(calls, [url])
  }

  @MainActor
  func testSelectionErrorsAreSanitizedAndMultipleURLsRejected() async {
    let url = URL(fileURLWithPath: "synthetic.png")
    var calls = 0
    let model = InspectionModel { _ in
      calls += 1
      throw CocoaError(.fileReadNoPermission, userInfo: [NSFilePathErrorKey: url.path])
    }
    await model.select(.success([url, url]))
    XCTAssertEqual(model.state, .rejected(.unavailable))
    XCTAssertEqual(calls, 0)
    await model.select(.success([url]))
    XCTAssertEqual(model.state, .rejected(.unavailable))
    XCTAssertFalse(InspectionError.unavailable.explanation.contains("synthetic"))
    XCTAssertEqual(calls, 1)
  }

  @MainActor
  func testRejectionClearsOldPlan() async throws {
    let image = try preview()
    let model = InspectionModel { url in
      if url.lastPathComponent == "one" { return image }
      throw InspectionError.rejected(.unsupportedAlpha(.present))
    }
    await model.select(.success([URL(fileURLWithPath: "one")]))
    XCTAssertEqual(model.state, .preview(image))
    await model.select(.success([URL(fileURLWithPath: "two")]))
    XCTAssertEqual(model.state, .rejected(.rejected(.unsupportedAlpha(.present))))
  }
}
