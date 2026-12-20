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
    XCTAssertTrue(app.buttons["convertJPEG"].isEnabled)
    XCTAssertEqual(app.buttons["convertJPEG"].label, "Convert to JPEG")
    XCTAssertFalse(app.buttons["saveJPEG"].exists)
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
    XCTAssertFalse(app.buttons["convertJPEG"].exists)
    XCTAssertFalse(app.buttons["saveJPEG"].exists)
    try app.performAccessibilityAudit(for: [.elementDetection, .sufficientElementDescription])
  }

  @MainActor
  func testConvertVerifyOpenExporterCancelAndDiscard() throws {
    let app = launch(SyntheticImage.heic)
    let convert = app.buttons["convertJPEG"]
    XCTAssertTrue(convert.waitForExistence(timeout: 10))
    XCTAssertFalse(app.buttons["saveJPEG"].exists)
    convert.tap()
    let save = app.buttons["saveJPEG"]
    XCTAssertTrue(save.waitForExistence(timeout: 10))
    XCTAssertEqual(save.label, "Save JPEG")
    XCTAssertTrue(app.descendants(matching: .any)["ready"].exists)
    XCTAssertEqual(app.staticTexts["jpegDimensions"].label, "32 × 64 pixels")
    XCTAssertFalse(app.staticTexts["jpegSize"].label.isEmpty)
    XCTAssertFalse(app.descendants(matching: .any)["preview"].exists)
    XCTAssertFalse(convert.exists)
    try app.performAccessibilityAudit(for: [.elementDetection, .sufficientElementDescription])
    save.tap()
    let dismiss = app.buttons.matching(
      NSPredicate(format: "label IN %@", ["Cancel", "Close"] as NSArray)
    ).firstMatch
    guard dismiss.waitForExistence(timeout: 10) else {
      XCTFail("The Files export sheet did not appear")
      return
    }
    dismiss.tap()
    XCTAssertTrue(dismiss.waitForNonExistence(timeout: 5))
    XCTAssertTrue(save.isEnabled)
    XCTAssertFalse(app.staticTexts["saveStatus"].label.contains("confirmed"))
    app.buttons["discardJPEG"].tap()
    XCTAssertTrue(save.waitForNonExistence(timeout: 5))
    XCTAssertFalse(app.descendants(matching: .any)["ready"].exists)
    XCTAssertTrue(app.buttons["chooseImage"].isEnabled)
  }
}
