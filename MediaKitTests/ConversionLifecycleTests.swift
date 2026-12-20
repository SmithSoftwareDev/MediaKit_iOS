import Foundation
import MediaKitCore
import XCTest

@testable import MediaKit

final class ConversionLifecycleTests: XCTestCase {
  private func selection(_ width: Int) throws -> Inspection {
    try Inspection(
      source: ImageConversionRequest(
        format: .heic, dimensions: PixelDimensions(width: width, height: 32),
        orientation: .up, content: .singleStill, dynamicRange: .sdr, bitsPerComponent: 8,
        alpha: .absent, colorSpace: .sRGB))
  }

  @MainActor
  func testCancellationDiscardsLateCompletionAndBlocksDuplicate() async throws {
    let input = try selection(64)
    let model = InspectionModel { _ in input }
    await model.select(.success([URL(fileURLWithPath: "first")]))
    let started = expectation(description: "Worker running")
    let gate = DispatchSemaphore(value: 0)
    let job = Task {
      await model.convert { selection in
        started.fulfill()
        guard gate.wait(timeout: .now() + 10) == .success else { throw ConversionError.encode }
        // A synchronous codec can return even after the caller requested cancellation.
        return JPEGOutput(bytes: Data([1]), dimensions: selection.plan.output.dimensions)
      }
    }
    await fulfillment(of: [started], timeout: 5)
    XCTAssertEqual(model.state, .converting)
    await model.convert { _ in
      XCTFail("Duplicate conversion started")
      throw ConversionError.encode
    }
    model.cancel()
    XCTAssertTrue(model.cancelling)
    gate.signal()
    await job.value
    XCTAssertEqual(model.state, .cancelled(input))
    XCTAssertFalse(model.busy)
  }

  @MainActor
  func testReplacementCannotPublishStaleResult() async throws {
    let first = try selection(64)
    let second = try selection(128)
    let model = InspectionModel { $0.lastPathComponent == "first" ? first : second }
    await model.select(.success([URL(fileURLWithPath: "first")]))
    let started = expectation(description: "First selection in flight")
    let gate = DispatchSemaphore(value: 0)
    let job = Task {
      await model.convert { input in
        started.fulfill()
        guard gate.wait(timeout: .now() + 10) == .success else { throw CancellationError() }
        return JPEGOutput(bytes: Data([1]), dimensions: input.plan.output.dimensions)
      }
    }
    await fulfillment(of: [started], timeout: 5)
    await model.select(.success([URL(fileURLWithPath: "second")]))
    gate.signal()
    await job.value
    XCTAssertEqual(model.state, .preview(second))
  }

  @MainActor
  func testFailureAndInterruptionNeverEnableExport() async throws {
    let input = try selection(64)
    let model = InspectionModel { _ in input }
    await model.select(.success([URL(fileURLWithPath: "first")]))
    await model.convert { _ in throw ConversionError.encode }
    XCTAssertEqual(model.state, .failed(input, .encode))
    await model.convert { _ in throw ConversionError.validation }
    XCTAssertEqual(model.state, .failed(input, .validation))
    await model.convert { _ in throw CancellationError() }
    XCTAssertEqual(model.state, .cancelled(input))
    model.clear()
    XCTAssertEqual(model.state, .empty)
  }
}
