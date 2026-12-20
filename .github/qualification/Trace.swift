// Supplemental diagnostics in a disposable copy of the UI test target.
// Only fixed categories leave the simulator. Never serialize the accessibility tree.
@MainActor
final class InspectionDiagnostics: XCTestCase {
  private func record(_ code: String) {
    let marker = "MKTrace-\(code)-EndTrace"
    print(marker)
    XCTContext.runActivity(named: marker) { _ in }
  }

  func testTracePreview() throws {
    try trace("HEIC", SyntheticImage.heic, "preview")
  }

  func testTraceRejection() throws {
    try trace("PNG", SyntheticImage.png, "rejected")
  }

  private func trace(_ kind: String, _ data: String, _ target: String) throws {
    let app = XCUIApplication()
    app.launchArguments = ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
    app.launchEnvironment["MEDIAKIT_TEST_IMAGE"] = data
    app.launch()
    let all = app.descendants(matching: .any)
    let found = all[target].waitForExistence(timeout: 10)
    record("\(kind)-wait-\(found ? "found" : "missing")")

    let ids = ["chooseImage", "readOnly", "preview", "outputDimensions", "rejected", "reason"]
    let labels = [
      ("preview", "JPEG plan preview"), ("outputDimensions", "32 × 64 pixels"),
      ("rejected", "Plan unavailable"), ("reason", "Other file types"),
      ("readOnly", "No image is converted or saved"), ("empty", "Choose one 8-bit SDR"),
      ("source", "Source details"), ("unsupported", "HEIC"), ("reading", "Inspecting image"),
    ]
    for id in ids {
      let matches = all.matching(identifier: id)
      let count = matches.count
      let texts = app.staticTexts.matching(identifier: id).count
      record("\(kind)-\(id)-matches\(min(count, 9))-texts\(min(texts, 9))")
    }
    for element in all.allElementsBoundByIndex {
      let label = element.label
      let id = ids.contains(element.identifier) ? element.identifier : "other"
      let role = element.elementType == .staticText ? "text" : "nontext"
      for (name, phrase) in labels where label.contains(phrase) {
        let match = label == phrase ? "exact" : "contains"
        record("\(kind)-\(id)-\(role)-\(match)-\(name)")
      }
    }
    try app.performAccessibilityAudit(for: [.elementDetection, .sufficientElementDescription]) {
      issue in
      let category =
        issue.auditType == .elementDetection ? "elementDetection" : "sufficientElementDescription"
      let value = issue.element?.identifier ?? ""
      let id = ids.contains(value) ? value : "other"
      let detail = issue.compactDescription.lowercased()
      let clue =
        ["image", "label", "button", "text", "description", "element"].first {
          detail.contains($0)
        } ?? "unknown"
      print("MKTrace-\(kind)-audit-\(category)-\(id)-\(clue)-EndTrace")
      return false
    }
  }
}
