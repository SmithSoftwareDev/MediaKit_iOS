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
  private func launch(_ image: String? = nil, flow: String, origin: TimeInterval? = nil)
    -> XCUIApplication
  {
    let app = XCUIApplication()
    app.launchArguments = ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
    if let image { app.launchEnvironment["MEDIAKIT_TEST_IMAGE"] = image }
    app.launchEnvironment["MEDIAKIT_UI_PROBE"] = flow
    if let origin { app.launchEnvironment["MEDIAKIT_PROBE_ORIGIN"] = String(origin) }
    traceUI("MKLaunch flow=\(flow) stage=requested")
    app.launch()
    let foreground = app.state == .runningForeground
    traceUI("MKLaunch flow=\(flow) stage=returned active=\(foreground ? 1 : 0)")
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
    guard let dismiss = importerDismissal(in: app) else {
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
    let app = launch(SyntheticImage.heic, flow: "preview")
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
    let app = launch(SyntheticImage.png, flow: "rejected")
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
    app.buttons.matching(savePredicate)
  }

  private var savePredicate: NSPredicate {
    NSPredicate(format: "label == %@ OR identifier == %@", "Save", "Save")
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
  private func importerDismissal(in app: XCUIApplication) -> XCUIElement? {
    let flow = "import"
    // Re-evaluate all descendant buttons as Files moves between containers.
    // Keep the former 10s existence + 10s stability budget, without a
    // label-only gate that can never admit an identifier-only button.
    let ready = stable(dismissButtons(app), timeout: 20)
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

  // Compare two distinct observations of the same presentation. Never emit
  // the hierarchy, labels, values, identifiers, frames or errors.
  private enum ExitRoute: String {
    case button, child, wrapper, navigation, toolbar, sheet
  }

  private struct ExportTree: Equatable {
    var saves: [CGRect] = []
    var buttons: [CGRect] = []
    var wrappers: [CGRect] = []
    var children: [CGRect] = []
    var navigation: [CGRect] = []
    var toolbars: [CGRect] = []
    var sheets: [CGRect] = []
    var alerts = 0
    var blocked = false
    var label = false
    var identifier = false

    var consistent: Bool {
      !blocked && alerts == 0 && saves.count <= 1 && wrappers.count <= 1
        && buttons.count + children.count <= 1
    }

    // A missing recursive node is not a negative live query. Positive
    // observations of the same role must agree before an action is allowed.
    func agrees(with direct: ExportTree) -> Bool {
      guard consistent, direct.consistent else { return false }
      return [
        (saves, direct.saves), (buttons, direct.buttons), (wrappers, direct.wrappers),
        (children, direct.children), (navigation, direct.navigation),
        (toolbars, direct.toolbars), (sheets, direct.sheets),
      ]
      .allSatisfy { root, live in root.isEmpty || root == live }
    }

    var counts: String {
      let roles = "b=\(buttons.count) w=\(wrappers.count) c=\(children.count)"
      let containers = "n=\(navigation.count) t=\(toolbars.count) s=\(sheets.count)"
      let flags = "label=\(label ? 1 : 0) id=\(identifier ? 1 : 0)"
      return
        "\(roles) \(containers) save=\(saves.count) alerts=\(alerts) \(flags) blocked=\(blocked ? 1 : 0)"
    }
  }

  private struct DirectState: Equatable {
    var tree = ExportTree()
    var field: CGRect?
    var usable: Set<ExitRoute> = []
    var saveHittable = false

    func frame(_ role: ExitRoute) -> CGRect? {
      switch role {
      case .button: return tree.buttons.first
      case .child: return tree.children.first
      case .wrapper: return tree.wrappers.first
      case .navigation: return tree.navigation.first
      case .toolbar: return tree.toolbars.first
      case .sheet: return tree.sheets.first
      }
    }

    var hitMask: String {
      let roles: [ExitRoute] = [.button, .wrapper, .child, .navigation, .toolbar, .sheet]
      return roles.map { usable.contains($0) ? "1" : "0" }.joined() + (saveHittable ? "1" : "0")
    }

    // Require an actual system document action or a synthetic document field.
    // Either is a positive witness that must disappear after dismissal.
    func route(in screen: CGRect) -> ExitRoute? {
      guard tree.consistent, tree.saves.isEmpty || saveHittable,
        let witness = tree.saves.first ?? field,
        !witness.isEmpty, screen.contains(witness)
      else { return nil }
      let center = CGPoint(x: witness.midX, y: witness.midY)
      func safe(_ frame: CGRect) -> Bool {
        !frame.isEmpty && screen.contains(frame) && !frame.intersects(witness)
      }
      if let button = tree.buttons.first {
        if let wrapper = tree.wrappers.first, !wrapper.contains(button) { return nil }
        return safe(button) && usable.contains(.button) ? .button : nil
      }
      if let child = tree.children.first {
        guard let parent = tree.wrappers.first, parent.contains(child) else { return nil }
        return safe(child) && usable.contains(.child) ? .child : nil
      }
      if let wrapper = tree.wrappers.first, usable.contains(.wrapper) {
        return safe(wrapper) ? .wrapper : nil
      }
      // A pull is permitted only on a unique live native container.
      // Never drag the Save action, a filename field, a wrapper or a window.
      guard center.y < screen.midY else { return nil }
      func anchor(_ frame: CGRect) -> Bool {
        frame.contains(center) && frame.width >= screen.width * 0.6
          && !witness.contains(CGPoint(x: frame.midX, y: frame.midY))
      }
      if tree.navigation.count + tree.toolbars.count == 1 {
        if let bar = tree.navigation.first, usable.contains(.navigation), anchor(bar) {
          return .navigation
        }
        if let bar = tree.toolbars.first, usable.contains(.toolbar), anchor(bar) {
          return .toolbar
        }
      }
      if tree.sheets.count == 1, usable.contains(.sheet), anchor(tree.sheets[0]) { return .sheet }
      return nil
    }
  }

  private var exportNames: [String] { ["Cancel", "Close", "Dismiss"] }

  @MainActor
  private func exportTree(_ app: XCUIApplication) -> ExportTree? {
    guard let root = try? app.snapshot() else { return nil }
    var pending = root.children.map { ($0, false) }
    var tree = ExportTree()
    while let (node, inCancel) = pending.popLast() {
      let named = exportNames.contains(node.label) || exportNames.contains(node.identifier)
      let wrapper = node.elementType == .other && named
      if wrapper || node.elementType == .button {
        tree.label = tree.label || exportNames.contains(node.label)
        tree.identifier = tree.identifier || exportNames.contains(node.identifier)
      }
      let frame = node.frame
      switch node.elementType {
      case .button:
        let save = node.label == "Save" || node.identifier == "Save"
        if save {
          tree.saves.append(frame)
          if !node.isEnabled || inCancel || named { tree.blocked = true }
        } else if named {
          tree.buttons.append(frame)
          if !node.isEnabled { tree.blocked = true }
        } else if inCancel {
          tree.children.append(frame)
          if !node.isEnabled || !node.label.isEmpty || !node.identifier.isEmpty {
            tree.blocked = true
          }
        }
      case .other where wrapper: tree.wrappers.append(frame)
      case .navigationBar: tree.navigation.append(frame)
      case .toolbar: tree.toolbars.append(frame)
      case .sheet: tree.sheets.append(frame)
      case .alert: tree.alerts += 1
      default: break
      }
      pending.append(contentsOf: node.children.map { ($0, inCancel || wrapper) })
    }
    return tree
  }

  @MainActor
  private func directExport(_ app: XCUIApplication, deadline: TimeInterval)
    -> (DirectState, [ExitRoute: XCUIElement], XCUIElement?)
  {
    var state = DirectState()
    var targets: [ExitRoute: XCUIElement] = [:]
    let names = exportNames as NSArray
    let predicate = NSPredicate(format: "label IN %@ OR identifier IN %@", names, names)
    let wrappers = app.otherElements.matching(predicate)
    func single(_ query: XCUIElementQuery, _ role: String) -> XCUIElement? {
      guard ProcessInfo.processInfo.systemUptime < deadline else {
        state.tree.blocked = true
        return nil
      }
      let matches = query.allElementsBoundByIndex
      if matches.count > 1 {
        state.tree.blocked = true
        traceUI("MKMultiple role=\(role)")
      }
      return matches.count == 1 ? matches.first : nil
    }

    // Same selector as the genuine local export method, independent of the
    // recursive tree. Never interact with the document witness.
    var witness = single(saveButtons(app), "save")
    if let save = witness {
      if let node = try? save.snapshot(), node.label == "Save" || node.identifier == "Save",
        !exportNames.contains(node.label), !exportNames.contains(node.identifier)
      {
        state.tree.saves = [node.frame]
        state.saveHittable = node.isEnabled && save.isHittable
      } else {
        state.tree.blocked = true
      }
    } else if !state.tree.blocked {
      let fields = app.textFields.matching(NSPredicate(format: "value BEGINSWITH %@", "MediaKit-"))
      if let field = single(fields, "field"), let node = try? field.snapshot(), node.isEnabled,
        let value = node.value as? String,
        value.range(
          of: #"^MediaKit-[A-Fa-f0-9]{8}(-[A-Fa-f0-9]{4}){3}-[A-Fa-f0-9]{12}(\.jpg)?$"#,
          options: .regularExpression) != nil, field.isHittable
      {
        state.field = node.frame
        witness = field
      }
    }

    func read(_ query: XCUIElementQuery, _ role: ExitRoute) -> [CGRect] {
      guard let element = single(query, role.rawValue) else { return [] }
      guard let node = try? element.snapshot() else {
        state.tree.blocked = true
        return []
      }
      if role == .button || role == .wrapper {
        let label = exportNames.contains(node.label)
        let identifier = exportNames.contains(node.identifier)
        state.tree.label = state.tree.label || label
        state.tree.identifier = state.tree.identifier || identifier
        if !(label || identifier) || node.label == "Save" || node.identifier == "Save" {
          state.tree.blocked = true
        }
      }
      if role == .child {
        if exportNames.contains(node.label) || exportNames.contains(node.identifier) {
          // A named descendant is already counted by the global button query.
          if state.tree.buttons != [node.frame] { state.tree.blocked = true }
          return []
        }
        if !node.label.isEmpty || !node.identifier.isEmpty { state.tree.blocked = true }
      }
      if node.isEnabled && !node.frame.isEmpty && element.isHittable {
        targets[role] = element
        state.usable.insert(role)
      }
      return [node.frame]
    }
    // Store observations after each query to avoid overlapping mutation of
    // the state being assembled by the nested helpers.
    let buttons = read(app.buttons.matching(predicate), .button)
    state.tree.buttons = buttons
    let parents = read(wrappers, .wrapper)
    state.tree.wrappers = parents
    if parents.count == 1 {
      let children = read(wrappers.buttons, .child)
      state.tree.children = children
    }
    let nav = read(app.navigationBars, .navigation)
    state.tree.navigation = nav
    let tools = read(app.toolbars, .toolbar)
    state.tree.toolbars = tools
    let sheets = read(app.sheets, .sheet)
    state.tree.sheets = sheets
    state.tree.alerts = app.alerts.count
    return (state, targets, witness)
  }

  @MainActor
  private func exportExit(in app: XCUIApplication, origin: TimeInterval)
    -> (ExitRoute, XCUIElement, XCUIElement)?
  {
    // Live reads are serial, not atomic. Bound the number of pairs as well as
    // their wall time. Reject late queries even if their values look correct.
    let deadline = ProcessInfo.processInfo.systemUptime + 90
    var prior: DirectState?
    var priorRoute: ExitRoute?
    func elapsed() -> Int { Int((ProcessInfo.processInfo.systemUptime - origin) * 1000) }
    for index in 1...3 {
      guard ProcessInfo.processInfo.systemUptime < deadline else { return nil }
      let root = exportTree(app)
      let before = elapsed()
      let active = app.state == .runningForeground
      if let root {
        traceUI("MKPair i=\(index) mode=root ms=\(before) active=\(active ? 1 : 0) \(root.counts)")
      } else {
        traceUI("MKPair unavailable=root")
      }
      let (live, targets, witness) = directExport(app, deadline: deadline)
      let front = app.state == .runningForeground
      let flags = "hit=\(live.hitMask) field=\(live.field == nil ? 0 : 1)"
      traceUI(
        "MKPair i=\(index) mode=live ms=\(elapsed()) active=\(front ? 1 : 0) \(live.tree.counts) \(flags)"
      )
      guard ProcessInfo.processInfo.systemUptime < deadline else { return nil }
      guard active, front, let root, root.agrees(with: live.tree),
        let route = live.route(in: app.frame), let target = targets[route], let witness
      else {
        prior = nil
        priorRoute = nil
        continue
      }
      if prior == live, priorRoute == route {
        let presenter = app.buttons["saveJPEG"]
        guard !(presenter.exists && presenter.isEnabled && presenter.isHittable),
          let document = try? witness.snapshot(), document.isEnabled, witness.isHittable,
          document.frame == (live.tree.saves.first ?? live.field),
          let action = try? target.snapshot(), action.isEnabled, target.isHittable,
          action.frame == live.frame(route), action.label != "Save", action.identifier != "Save",
          app.state == .runningForeground, ProcessInfo.processInfo.systemUptime < deadline
        else { return nil }
        traceUI("MKChosen i=\(index) route=\(route.rawValue)")
        return (route, target, witness)
      }
      prior = live
      priorRoute = route
    }
    return nil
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
    let origin = ProcessInfo.processInfo.systemUptime
    let app = launch(SyntheticImage.heic, flow: "cancel", origin: origin)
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
    let unsavedSize = app.staticTexts["jpegSize"].label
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
    XCTAssertEqual(saveButtons(app).count, 0)
    transition(app, "export", "presenter")
    launchSheet.tap()
    transition(app, "export", "tapped")
    guard let (route, dismiss, documentWitness) = exportExit(in: app, origin: origin),
      app.state == .runningForeground
    else {
      hierarchy(app, "export")
      XCTFail("The Files export sheet did not present a unique dismissal control")
      return
    }
    traceUI("MKExit route=\(route.rawValue) phase=selected")
    traceUI("MKAct ms=\(Int((ProcessInfo.processInfo.systemUptime - origin) * 1000))")
    switch route {
    case .button, .child, .wrapper:
      dismiss.tap()
    case .navigation, .toolbar, .sheet:
      dismiss.swipeDown(velocity: .fast)
    }
    traceUI("MKDone ms=\(Int((ProcessInfo.processInfo.systemUptime - origin) * 1000))")
    if route == .button || route == .child || route == .wrapper {
      XCTAssertTrue(dismiss.waitForNonExistence(timeout: 5))
    }
    XCTAssertTrue(documentWitness.waitForNonExistence(timeout: 5))
    XCTAssertEqual(saveButtons(app).count, 0)
    XCTAssertNotNil(stable(presenter, timeout: 5))
    XCTAssertTrue(app.wait(for: .runningForeground, timeout: 5))
    transition(app, "export", "returned")
    XCTAssertTrue(save.isEnabled)
    XCTAssertTrue(app.descendants(matching: .any)["ready"].exists)
    XCTAssertEqual(app.staticTexts["jpegDimensions"].label, "32 × 64 pixels")
    XCTAssertEqual(app.staticTexts["jpegSize"].label, unsavedSize)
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
    traceUI("MKExit route=\(route.rawValue) phase=returned")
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
