import XCTest

final class MediaKitUITests: XCTestCase {
  @MainActor
  private func launch(_ image: String? = nil) -> XCUIApplication {
    let app = XCUIApplication()
    app.launchArguments = ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
    if let image { app.launchEnvironment["MEDIAKIT_TEST_IMAGE"] = image }
    app.launch()
    return app
  }

  @MainActor
  func testOpenFilesAndCancel() {
    let app = launch()
    let choose = app.buttons["chooseImage"]
    XCTAssertTrue(choose.waitForExistence(timeout: 10))
    XCTAssertEqual(choose.label, "Choose image")
    choose.tap()
    let dismiss = app.buttons.matching(
      NSPredicate(format: "label IN %@", ["Cancel", "Close"] as NSArray)
    ).firstMatch
    guard dismiss.waitForExistence(timeout: 10) else {
      XCTFail("Missing Files dismissal control")
      return
    }
    dismiss.tap()
    XCTAssertTrue(dismiss.waitForNonExistence(timeout: 5))
    XCTAssertTrue(choose.isHittable)
    XCTAssertFalse(app.descendants(matching: .any)["preview"].exists)
    XCTAssertFalse(app.descendants(matching: .any)["rejected"].exists)
  }

  @MainActor
  func testSupportedPlanIsClearlyLabeledAsPreview() throws {
    let app = launch(SyntheticImage.heic)
    let preview = app.descendants(matching: .any)["preview"]
    XCTAssertTrue(preview.waitForExistence(timeout: 10))
    XCTAssertEqual(app.descendants(matching: .any).matching(identifier: "preview").count, 1)
    XCTAssertEqual(preview.label, "JPEG plan preview")
    XCTAssertEqual(app.staticTexts["outputDimensions"].label, "32 × 64 pixels")
    XCTAssertTrue(app.staticTexts["readOnly"].label.contains("No image is converted or saved"))
    XCTAssertFalse(app.descendants(matching: .any)["rejected"].exists)
    try app.performAccessibilityAudit(for: [.elementDetection, .sufficientElementDescription])
  }

  @MainActor
  func testUnsupportedImageHasReadableReasonAndNoPlan() throws {
    let app = launch(SyntheticImage.png)
    let rejected = app.descendants(matching: .any)["rejected"]
    XCTAssertTrue(rejected.waitForExistence(timeout: 10))
    XCTAssertEqual(app.descendants(matching: .any).matching(identifier: "rejected").count, 1)
    XCTAssertEqual(rejected.label, "Plan unavailable")
    XCTAssertTrue(app.staticTexts["reason"].label.contains("HEIC"))
    XCTAssertFalse(app.descendants(matching: .any)["preview"].exists)
    XCTAssertTrue(app.buttons["chooseImage"].isEnabled)
    try app.performAccessibilityAudit(for: [.elementDetection, .sufficientElementDescription])
  }
}
