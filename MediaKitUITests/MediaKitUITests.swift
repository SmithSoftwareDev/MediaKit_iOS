import CoreGraphics
import XCTest

// Only static roles and numeric counts enter the public diagnostic channel.
// Activities also survive when the test runner omits stdout from its log.
private func traceUI(_ marker: String) {
  print(marker)
  XCTContext.runActivity(named: marker) { _ in }
}

private func recordAuditIssue(_ issue: XCUIAccessibilityAuditIssue, screen: String) {
  let role: String
  switch issue.element?.identifier {
  case "chooseImage": role = "choose"
  case "convertJPEG": role = "convert"
  case "ready": role = "ready"
  case "jpegDimensions": role = "dimensions"
  case "jpegSize": role = "size"
  case "saveStatus": role = "status"
  case "saveJPEG": role = "save"
  case "discardJPEG": role = "discard"
  case nil: role = "none"
  default: role = "other"
  }
  let detection = issue.auditType.contains(.elementDetection)
  let description = issue.auditType.contains(.sufficientElementDescription)
  traceUI(
    "MKAudit screen=\(screen) detection=\(detection ? 1 : 0) description=\(description ? 1 : 0) role=\(role)"
  )
}

final class MediaKitUITests: XCTestCase {
  @MainActor
  private func launch(_ image: String? = nil, flow: String? = nil) -> XCUIApplication {
    let app = XCUIApplication()
    app.launchArguments = ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
    if let image { app.launchEnvironment["MEDIAKIT_TEST_IMAGE"] = image }
    if let flow { app.launchEnvironment["MEDIAKIT_UI_PROBE"] = flow }
    app.launch()
    return app
  }

  // Capture state only. Never activate Files, touch another process's UI or
  // infer a sheet solely from the fact that the presenter was tapped.
  @MainActor
  private func transition(_ app: XCUIApplication, _ flow: String, _ step: String) {
    let active = app.state == .runningForeground
    traceUI("MKStep flow=\(flow) step=\(step) active=\(active ? 1 : 0)")
    if ["presenter", "returned", "confirmed"].contains(step) {
      XCTAssertTrue(active, "MediaKit was not in the foreground")
    }
  }

  @MainActor
  private func hierarchy(_ app: XCUIApplication, _ flow: String) {
    let files = XCUIApplication(bundleIdentifier: "com.apple.DocumentsApp")
    let foreground = files.state == .runningForeground
    let snapshot = try? app.snapshot()
    var pending = snapshot?.children ?? []
    var windows = 0
    var alerts = 0
    var bars = 0
    var sheets = 0
    while let node = pending.popLast() {
      switch node.elementType {
      case .window: windows += 1
      case .alert: alerts += 1
      case .navigationBar, .toolbar: bars += 1
      case .sheet: sheets += 1
      default: break
      }
      pending.append(contentsOf: node.children)
    }
    let flags = "files=\(foreground ? 1 : 0) snapshot=\(snapshot == nil ? 0 : 1)"
    traceUI(
      "MKContext flow=\(flow) \(flags) windows=\(windows) alerts=\(alerts) bars=\(bars) sheets=\(sheets)"
    )
  }

  @MainActor
  func testOpenFilesAndCancel() {
    traceUI("MKBegin flow=import")
    let app = launch(flow: "import")
    let choose = app.buttons["chooseImage"]
    XCTAssertTrue(choose.waitForExistence(timeout: 10))
    XCTAssertEqual(choose.label, "Choose image")
    let presenter = app.buttons.matching(identifier: "chooseImage")
    XCTAssertNotNil(stable(presenter))
    XCTAssertTrue(actionable(dismissButtons(app)).isEmpty)
    transition(app, "import", "presenter")
    choose.tap()
    transition(app, "import", "tapped")
    guard let dismiss = dismissal(in: app, flow: "import") else {
      XCTFail("Missing Files dismissal control")
      return
    }
    dismiss.tap()
    XCTAssertTrue(dismiss.waitForNonExistence(timeout: 5))
    XCTAssertNotNil(stable(presenter, timeout: 5))
    XCTAssertTrue(app.wait(for: .runningForeground, timeout: 5))
    transition(app, "import", "returned")
    XCTAssertTrue(choose.isHittable)
    XCTAssertFalse(app.descendants(matching: .any)["preview"].exists)
    XCTAssertFalse(app.descendants(matching: .any)["rejected"].exists)
  }

  @MainActor
  func testSupportedPlanIsClearlyLabeledAsPreview() throws {
    traceUI("MKBegin flow=preview")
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
    try app.performAccessibilityAudit(for: [.elementDetection, .sufficientElementDescription]) {
      recordAuditIssue($0, screen: "preview")
      return false
    }
  }

  @MainActor
  func testUnsupportedImageHasReadableReasonAndNoPlan() throws {
    traceUI("MKBegin flow=rejected")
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
    try app.performAccessibilityAudit(for: [.elementDetection, .sufficientElementDescription]) {
      recordAuditIssue($0, screen: "rejected")
      return false
    }
  }

  // Never combine a label, identifier and frame from three different
  // generations of a moving view. Hittability still needs a live element.
  @MainActor
  private func actionable(_ query: XCUIElementQuery) -> [XCUIElement] {
    query.allElementsBoundByIndex.filter {
      $0.exists && $0.isEnabled && !$0.frame.isEmpty && $0.isHittable
    }
  }

  @MainActor
  private func stable(
    _ query: XCUIElementQuery, timeout: TimeInterval = 10,
    whilePresented: () -> Bool = { true }
  ) -> XCUIElement? {
    let deadline = ProcessInfo.processInfo.systemUptime + timeout
    var previous: (String, String, CGRect)?
    repeat {
      let start = ProcessInfo.processInfo.systemUptime
      var complete = true
      var controls: [(XCUIElement, String, String, CGRect)] = []
      for element in query.allElementsBoundByIndex {
        guard let snapshot = try? element.snapshot() else {
          complete = false
          break
        }
        if snapshot.isEnabled && !snapshot.frame.isEmpty && element.isHittable {
          controls.append((element, snapshot.identifier, snapshot.label, snapshot.frame))
        }
      }
      let eligible = complete && controls.count == 1 && whilePresented()
      let now = ProcessInfo.processInfo.systemUptime
      if now - start > 1 || !complete || now >= deadline {
        let elapsed = min(999999, Int((now - start) * 1000))
        traceUI("MKPoll ms=\(elapsed) complete=\(complete ? 1 : 0) late=\(now >= deadline ? 1 : 0)")
      }
      guard ProcessInfo.processInfo.systemUptime < deadline else { break }
      if eligible, let (element, identifier, label, frame) = controls.first {
        let current = (identifier, label, frame)
        if let previous, previous == current { return element }
        previous = current
      } else {
        previous = nil
      }
      RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.2))
    } while ProcessInfo.processInfo.systemUptime < deadline
    traceUI("MKPoll exhausted")
    return nil
  }

  @MainActor
  private func saveButtons(_ app: XCUIApplication) -> XCUIElementQuery {
    app.buttons.matching(NSPredicate(format: "label == %@ OR identifier == %@", "Save", "Save"))
  }

  @MainActor
  private func dismissButtons(_ app: XCUIApplication) -> XCUIElementQuery {
    app.buttons.matching(dismissPredicate)
  }

  private var dismissPredicate: NSPredicate {
    let names = ["Cancel", "Close"] as NSArray
    return NSPredicate(format: "label IN %@ OR identifier IN %@", names, names)
  }

  @MainActor
  private func traceSheet(_ app: XCUIApplication, flow: String) {
    transition(app, flow, "missing")
    hierarchy(app, flow)
    let names = ["Cancel", "Close"] as NSArray
    let scopes = [
      ("all", app.buttons),
      ("dismiss", dismissButtons(app)),
      ("label", app.buttons.matching(NSPredicate(format: "label IN %@", names))),
      ("identifier", app.buttons.matching(NSPredicate(format: "identifier IN %@", names))),
      ("navigation", app.navigationBars.buttons.matching(dismissPredicate)),
      ("toolbar", app.toolbars.buttons.matching(dismissPredicate)),
      ("sheet", app.sheets.buttons.matching(dismissPredicate)),
      ("other", app.otherElements.matching(dismissPredicate)),
      ("save", saveButtons(app)),
    ]
    for (scope, query) in scopes {
      let nodes = query.allElementsBoundByIndex.filter { $0.exists }
      let enabled = nodes.filter { $0.isEnabled }
      let usable = enabled.filter { !$0.frame.isEmpty && $0.isHittable }
      traceUI(
        "MKSheet flow=\(flow) scope=\(scope) matches=\(nodes.count) enabled=\(enabled.count) actionable=\(usable.count)"
      )
    }
  }

  @MainActor
  private func dismissal(in app: XCUIApplication, flow: String) -> XCUIElement? {
    // Re-evaluate all descendant buttons as Files moves between containers.
    // Keep the former 10s existence + 10s stability budget, without a
    // label-only gate that can never admit an identifier-only button.
    let ready = stable(dismissButtons(app), timeout: 20) {
      flow == "import" || self.saveButtons(app).count == 1
    }
    guard let control = ready else {
      traceSheet(app, flow: flow)
      return nil
    }
    transition(app, flow, "dismissible")
    hierarchy(app, flow)
    guard let snapshot = try? control.snapshot(), snapshot.isEnabled, !snapshot.frame.isEmpty,
      control.isHittable, actionable(dismissButtons(app)).count == 1
    else { return nil }
    let label = ["Cancel", "Close"].contains(snapshot.label)
    let identifier = ["Cancel", "Close"].contains(snapshot.identifier)
    guard label || identifier else { return nil }
    traceUI("MKDismiss flow=\(flow) label=\(label ? 1 : 0) identifier=\(identifier ? 1 : 0)")
    return control
  }

  @MainActor
  private func title(_ name: String, in app: XCUIApplication) -> Bool {
    // A back button or a row in the provider list is not a current destination.
    let bars = app.navigationBars.matching(identifier: name)
    let titles = app.navigationBars.staticTexts.matching(NSPredicate(format: "label == %@", name))
    guard app.navigationBars.matching(identifier: "iCloud Drive").count == 0 else { return false }
    if bars.count == 1 || titles.count == 1 { return true }
    // A title menu is a button. Do not confuse a leading back button for it.
    let buttons = app.navigationBars.buttons.matching(NSPredicate(format: "label == %@", name))
    let centers = actionable(buttons).filter {
      $0.frame.minX < app.frame.midX && $0.frame.maxX > app.frame.midX
    }
    return centers.count == 1
  }

  @MainActor
  private func localSave(_ app: XCUIApplication, enteredFolder: inout Bool) -> XCUIElement? {
    let root = "On My iPhone"
    let folder = "MediaKit Local Test"
    let save = saveButtons(app)
    guard save.element(boundBy: 0).waitForExistence(timeout: 10) else {
      traceSheet(app, flow: "save")
      XCTFail("Missing Files save action")
      return nil
    }
    // The save action may enter the tree before Files restores its directory.
    hierarchy(app, "save")
    let deadline = ProcessInfo.processInfo.systemUptime + 2
    while !title(root, in: app) && !(enteredFolder && title(folder, in: app))
      && ProcessInfo.processInfo.systemUptime < deadline
    {
      RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.2))
    }
    if !(enteredFolder && title(folder, in: app)) && !title(root, in: app) {
      // Navigate only through an explicit local location, never a default provider.
      let location = app.staticTexts.matching(NSPredicate(format: "label == %@", root))
      if actionable(location).isEmpty {
        let back = app.navigationBars.buttons.matching(
          NSPredicate(format: "label IN %@", ["Back", "Browse", "Locations"] as NSArray))
        guard let browse = stable(back, timeout: 5) else {
          XCTFail("No unambiguous route to the local Files location")
          return nil
        }
        browse.tap()
      }
      guard let local = stable(location, timeout: 5) else {
        XCTFail("On My iPhone unavailable")
        return nil
      }
      local.tap()
    }

    if !enteredFolder || !title(folder, in: app) {
      let localAction = saveButtons(app)
      if !enteredFolder,
        let rootSave = stable(
          localAction, timeout: 5, whilePresented: { self.title(root, in: app) })
      {
        print("MKFiles root=eligible")
        return rootSave
      }
      guard title(root, in: app) else {
        XCTFail("Could not establish the active On My iPhone navigation title")
        return nil
      }
      // When root Save is unavailable, use only the empty directory prepared
      // under this simulator's local provider. No user or cloud folder fallback.
      let row = NSPredicate(format: "label == %@ OR label BEGINSWITH %@", folder, folder + ",")
      let cells = app.cells.matching(row)
      let entries = cells.count == 0 ? app.staticTexts.matching(row) : cells
      guard let entry = stable(entries, timeout: 5, whilePresented: { self.title(root, in: app) })
      else {
        XCTFail("No actionable root Save or dedicated local test folder")
        return nil
      }
      print("MKFiles root=folderRoute")
      entry.tap()
      enteredFolder = true
    }

    let inside = saveButtons(app)
    guard let action = stable(inside, timeout: 5, whilePresented: { self.title(folder, in: app) })
    else {
      XCTFail("Expected a writable dedicated local Files folder")
      return nil
    }
    print("MKFiles folder=eligible")
    return action
  }

  @MainActor
  func testConvertVerifyOpenExporterCancelAndDiscard() throws {
    traceUI("MKBegin flow=cancel")
    let app = launch(SyntheticImage.heic, flow: "cancel")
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
    try app.performAccessibilityAudit(for: [.elementDetection, .sufficientElementDescription]) {
      recordAuditIssue($0, screen: "ready")
      return false
    }
    let presenter = app.buttons.matching(identifier: "saveJPEG")
    guard let launchSheet = stable(presenter) else {
      XCTFail("Export control never became actionable")
      return
    }
    XCTAssertTrue(actionable(dismissButtons(app)).isEmpty)
    transition(app, "export", "presenter")
    launchSheet.tap()
    transition(app, "export", "tapped")
    guard let dismiss = dismissal(in: app, flow: "export") else {
      XCTFail("The Files export sheet did not present a unique dismissal control")
      return
    }
    dismiss.tap()
    XCTAssertTrue(dismiss.waitForNonExistence(timeout: 5))
    XCTAssertNotNil(stable(presenter, timeout: 5))
    XCTAssertTrue(app.wait(for: .runningForeground, timeout: 5))
    transition(app, "export", "returned")
    XCTAssertTrue(save.isEnabled)
    XCTAssertTrue(app.staticTexts["saveStatus"].exists)
    XCTAssertFalse(app.staticTexts["saveStatus"].label.contains("confirmed"))
    XCTAssertTrue(
      [
        "Choose a new location in Files to keep this JPEG.",
        "Save cancelled. The JPEG is still ready.",
      ]
      .contains(app.staticTexts["saveStatus"].label))
    app.buttons["discardJPEG"].tap()
    XCTAssertTrue(save.waitForNonExistence(timeout: 5))
    XCTAssertFalse(app.descendants(matching: .any)["ready"].exists)
    XCTAssertTrue(app.buttons["chooseImage"].isEnabled)
  }
}

#if targetEnvironment(simulator)
  extension MediaKitUITests {
    @MainActor
    func testSaveTwoLocalCopiesThroughFiles() throws {
      traceUI("MKBegin flow=save")
      let app = launch(SyntheticImage.heic, flow: "save")
      let convert = app.buttons["convertJPEG"]
      XCTAssertTrue(convert.waitForExistence(timeout: 10))
      convert.tap()
      let present = app.buttons["saveJPEG"]
      let confirmed = app.staticTexts.matching(
        NSPredicate(
          format: "identifier == %@ AND label == %@", "saveStatus", "Files confirmed the save.")
      ).element

      var enteredFolder = false
      for index in 0..<2 {
        let flow = index == 0 ? "first" : "second"
        guard present.waitForExistence(timeout: 10), present.isEnabled,
          let open = stable(app.buttons.matching(identifier: "saveJPEG"))
        else {
          XCTFail("Missing enabled export control")
          return
        }
        transition(app, flow, "presenter")
        open.tap()
        transition(app, flow, "tapped")
        guard let save = localSave(app, enteredFolder: &enteredFolder) else { return }
        // A previous save's confirmation must disappear before a new one counts.
        XCTAssertFalse(confirmed.exists)
        guard save.isEnabled, save.isHittable, actionable(saveButtons(app)).count == 1,
          title(enteredFolder ? "MediaKit Local Test" : "On My iPhone", in: app)
        else {
          XCTFail("Expected writable On My iPhone destination")
          return
        }
        transition(app, flow, "writable")
        save.tap()
        guard save.waitForNonExistence(timeout: 10), confirmed.waitForExistence(timeout: 10),
          stable(app.buttons.matching(identifier: "saveJPEG"), timeout: 5) != nil
        else {
          XCTFail("Files did not confirm a new copy")
          return
        }
        XCTAssertTrue(app.wait(for: .runningForeground, timeout: 5))
        transition(app, flow, "confirmed")
      }
      XCTAssertTrue(present.isEnabled)
      // A save callback and an enabled button alone cannot identify which
      // accessibility hierarchy is still presented. Require the returned UI
      // across two samples and audit the full screen even if readiness fails.
      let status = app.staticTexts.matching(identifier: "saveStatus")
      let sheetSave = saveButtons(app)
      let backInApp = stable(app.buttons.matching(identifier: "saveJPEG"), timeout: 5) {
        confirmed.exists && status.count == 1 && app.buttons["discardJPEG"].isEnabled
          && self.actionable(sheetSave).isEmpty && self.actionable(self.dismissButtons(app)).isEmpty
      }
      if backInApp == nil { traceSheet(app, flow: "saved") }
      XCTAssertNotNil(backInApp, "Post-save application controls did not settle")
      traceUI(
        "MKSaved settled=\(backInApp == nil ? 0 : 1) confirmed=\(confirmed.exists ? 1 : 0) statuses=\(status.count)"
      )
      try app.performAccessibilityAudit(for: [.elementDetection, .sufficientElementDescription]) {
        recordAuditIssue($0, screen: "saved")
        return false
      }
    }
  }
#endif
