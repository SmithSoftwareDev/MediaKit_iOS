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
    if flow == "cancel" {
      app.launchEnvironment["MEDIAKIT_SHEET_PROBE"] = "1"
      XCUIDevice.shared.orientation = .portrait
    }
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
    let origin = uptime()
    let app = launch(flow: "import", origin: origin)
    let choose = app.buttons["chooseImage"]
    XCTAssertTrue(choose.waitForExistence(timeout: 10))
    XCTAssertEqual(choose.label, "Choose image")
    let presenter = app.buttons.matching(identifier: "chooseImage")
    XCTAssertNotNil(stable(presenter))
    XCTAssertTrue(actionable(dismissButtons(app)).isEmpty)
    transition(app, "import", "presenter")
    choose.tap()
    transition(app, "import", "tapped")
    guard let dismiss = importerDismissal(in: app, origin: origin) else {
      XCTFail("Missing Files dismissal control")
      return
    }
    dismiss.tap()
    XCTAssertTrue(dismiss.waitForNonExistence(timeout: 5))
    XCTAssertNotNil(stable(presenter, timeout: 5))
    XCTAssertTrue(app.wait(for: .runningForeground, timeout: 5))
    transition(app, "import", "returned")
    journal("import returned \(Int((uptime() - origin) * 1000))")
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
  private func importerDismissal(in app: XCUIApplication, origin: TimeInterval) -> XCUIElement? {
    let flow = "import"
    // Re-evaluate all descendant buttons as Files moves between containers.
    // Keep the former 10s existence + 10s stability budget, without a
    // label-only gate that can never admit an identifier-only button.
    let ready = stable(dismissButtons(app), timeout: 20)
    guard let control = ready else {
      traceSheet(app, flow: flow)
      return nil
    }
    inspectBoundary(app, flow: "import", origin: origin)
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

  // Synthetic geometry and identity stay local. No raw AX text in receipts.
  private struct Part: Equatable {
    let type: XCUIElement.ElementType
    let label: String
    let identifier: String
    let frame: CGRect
    let enabled: Bool
    let field: String?
  }

  private struct Node: Equatable {
    let path: [Int]
    let part: Part
  }

  // Semantic discovery uses the app-wide query only for discovery and contradictions. A
  // window, a generic ancestor and an unattached wrapper cannot authorize a dismissal.
  private enum ExitIssue: String, Error {
    case baseline, inactive, alert, presenter, unavailable, noTarget, duplicate, conflict
    case noDocument, badField, nonButton, blockedWrapper, blockedButton, blockedDocument
    case noSheet, noOwner, competing, background, geometry, changed, unsafePath
    case deadlineBefore, deadlineAfter, finalMismatch
  }

  private struct Selection: Equatable {
    let screen: CGRect
    let owner: String
    let ownerID: String
    let frame: CGRect
    let semantic: String
    let target: Part
    let save: Part
    let field: Part
    var pull: Pull? = nil
    var route: String { pull == nil ? "button" : "pull" }
    let witness = "save"
  }

  private struct Control {
    let selection: Selection
    let container: XCUIElement
    let target: XCUIElement
    let witness: XCUIElement
    let field: XCUIElement
  }

  private struct Observation {
    let start: Int
    let end: Int
    let index: Int
    let selection: Selection

    func marker(_ stage: String) -> String {
      let scope = "owner=\(selection.owner) route=\(selection.route) witness=\(selection.witness)"
      let hits = selection.pull == nil ? "11" : "01"
      let interaction = "semantic=\(selection.semantic) unique=1 same=1 active=1 alerts=0 presenter=0 hit=\(hits) conflict=0"
      return "MKScope v=7 stage=\(stage) i=\(index) from=\(start) to=\(end) \(scope) \(interaction)"
    }
  }

  // The method-specific ordered XCTest activity stream is distinct from console diagnostics.
  @MainActor
  private func receipt(_ value: String) {
    print("MK7D[\(value)]")
    XCTContext.runActivity(named: "MK7A[\(value)]") { _ in }
  }

  private var exitNames: [String] { ["Cancel", "Close", "Dismiss"] }

  private func named(_ part: Part, _ names: [String]) -> Bool {
    names.contains(part.label) || names.contains(part.identifier)
  }

  private func containerType(_ part: Part) -> String? {
    switch part.type {
    case .navigationBar: return "navigation"
    case .toolbar: return "toolbar"
    case .sheet: return "sheet"
    default: return nil
    }
  }

  private func uptime() -> TimeInterval { ProcessInfo.processInfo.systemUptime }

  @MainActor
  private func checked<Value>(_ deadline: TimeInterval, _ operation: () throws -> Value) throws
    -> Value
  {
    guard uptime() < deadline else { throw ExitIssue.deadlineBefore }
    let value = try operation()
    guard uptime() < deadline else { throw ExitIssue.deadlineAfter }
    return value
  }

  @MainActor
  private func projection(_ element: XCUIElement, _ deadline: TimeInterval) throws -> [Node] {
    let snapshot = try checked(deadline) { try element.snapshot() }
    var stack = [(snapshot, [Int]())]
    var nodes = [Node]()
    while let (item, path) = stack.popLast() {
      guard nodes.count < 4096, path.count <= 64 else { throw ExitIssue.unavailable }
      let part = Part(
        type: item.elementType, label: item.label, identifier: item.identifier,
        frame: item.frame, enabled: item.isEnabled,
        field: item.elementType == .textField ? item.value as? String : nil)
      nodes.append(Node(path: path, part: part))
      for (index, child) in item.children.enumerated().reversed() {
        stack.append((child, path + [index]))
      }
    }
    return nodes
  }

  private func subtree(_ nodes: [Node], at path: [Int]) -> [Node] {
    nodes.filter { $0.path.starts(with: path) }.map {
      Node(path: Array($0.path.dropFirst(path.count)), part: $0.part)
    }
  }

  private func relevant(_ part: Part) -> Bool {
    if part.type == .textField { return part.field?.hasPrefix("MediaKit-") == true }
    return (part.type == .button || part.type == .other) && named(part, exitNames + ["Save"])
  }

  private func baseline(_ root: [Node]) throws -> [Node] {
    guard root.filter({ $0.part.identifier == "saveJPEG" && $0.part.type == .button }).count == 1,
      !root.contains(where: {
        relevant($0.part) || $0.part.type == .alert || $0.part.type == .sheet
          || $0.part.type == .toolbar
      })
    else { throw ExitIssue.baseline }
    let bars = root.filter { $0.part.type == .navigationBar }
    if bars.isEmpty { return [] }
    guard bars.count == 1 else { throw ExitIssue.baseline }
    let bar = subtree(root, at: bars[0].path)
    guard bar.contains(where: { named($0.part, ["MediaKit"]) }) else { throw ExitIssue.baseline }
    return bar
  }

  private func predicate(_ values: [String]) -> NSPredicate {
    let names = values as NSArray
    return NSPredicate(format: "label IN %@ OR identifier IN %@", names, names)
  }

  @MainActor
  private func elements(_ query: XCUIElementQuery, _ deadline: TimeInterval) throws -> [XCUIElement]
  {
    try checked(deadline) { query.allElementsBoundByAccessibilityElement }
  }

  @MainActor
  private func unobstructed(_ app: XCUIApplication, _ deadline: TimeInterval) throws {
    guard try checked(deadline, { app.state == .runningForeground }) else {
      throw ExitIssue.inactive
    }
    guard try checked(deadline, { app.alerts.count == 0 }) else { throw ExitIssue.alert }
    let presenter = app.buttons["saveJPEG"]
    if try checked(deadline, { presenter.exists && presenter.isEnabled && presenter.isHittable }) {
      throw ExitIssue.presenter
    }
  }

  // Unknown is distinct from an observed zero. No values, coordinates,
  // labels, IDs or unfiltered error text enter the activity stream.
  private struct Reading {
    var buttons = "-"
    var wrappers = "-"
    var semantic = "unknown"
    var target = "-"
    var save = "-"
    var field = "-"
    var owner = "unknown"

    var flags: String {
      "\(buttons)\(wrappers) \(semantic) \(target)\(save)\(field) \(owner)"
    }
  }

  private func journal(_ row: String) {
    print("MK9D[\(row)]")
    XCTContext.runActivity(named: "MK9A[\(row)]") { _ in }
  }

  private func digit(_ number: Int) -> String { String(min(9, number)) }
  private func bit(_ value: Bool) -> String { value ? "1" : "0" }

  private func meaning(_ part: Part) -> String {
    let choices = (exitNames + ["Save"]).filter { named(part, [$0]) }
    guard choices.count == 1, let name = choices.first,
      part.label.isEmpty || part.label == name
    else { return "conflict" }
    return name.lowercased()
  }

  private var documentField: NSPredicate {
    NSPredicate(format: "value BEGINSWITH %@", "MediaKit-")
  }

  private func document(_ part: Part) -> Bool {
    guard part.type == .textField, let value = part.field else { return false }
    let name = value.hasSuffix(".jpg") ? String(value.dropLast(4)) : value
    guard name.hasPrefix("MediaKit-") else { return false }
    let id = String(name.dropFirst("MediaKit-".count))
    return id.utf8.count == 36 && UUID(uuidString: id) != nil
  }

  @MainActor
  private func read(_ handle: XCUIElement, _ deadline: TimeInterval) throws -> Part {
    // Scalar revalidation uses the bound live attributes. The path check
    // consumes whole projections, including their descendants, separately.
    try checked(deadline) {
      guard handle.exists else { throw ExitIssue.unavailable }
      let type = handle.elementType
      return Part(type: type, label: handle.label, identifier: handle.identifier,
                  frame: handle.frame, enabled: handle.isEnabled,
                  field: type == .textField ? handle.value as? String : nil)
    }
  }

  @MainActor
  private func hit(_ handle: XCUIElement, _ part: Part, _ deadline: TimeInterval) throws -> Bool {
    guard part.enabled, !part.frame.isEmpty else { return false }
    return try checked(deadline) { handle.isHittable }
  }

  // Only typed, presented owners can qualify. Do not rank branches by size
  // or compare unrelated descendants. The owner must contain ALL three live
  // controls. A duplicate or a partial competing owner is ambiguous.
  @MainActor
  private func owner(
    _ app: XCUIApplication, _ controls: [Part], _ background: [Node], _ screen: CGRect,
    _ deadline: TimeInterval
  ) throws -> (XCUIElement, Part) {
    let names = predicate(exitNames + ["Save"])
    let sheets = try elements(app.sheets, deadline)
    let bars = try elements(app.navigationBars.containing(names), deadline)
    let tools = try elements(app.toolbars.containing(names), deadline)
    let scopes = sheets + bars + tools
    guard !scopes.isEmpty else { throw ExitIssue.noOwner }
    guard scopes.count == 1, let scope = scopes.first else { throw ExitIssue.competing }
    let tree = try projection(scope, deadline)
    guard let part = tree.first?.part, containerType(part) != nil, part.enabled,
      !part.frame.isEmpty, screen.contains(part.frame),
      controls.allSatisfy({ part.frame.contains($0.frame) })
    else { throw ExitIssue.geometry }
    guard
      !tree.contains(where: {
        $0.part.type == .alert || $0.part.identifier == "saveJPEG"
          || named($0.part, ["MediaKit", "iCloud Drive"])
      })
    else { throw ExitIssue.background }
    let local = tree.filter { relevant($0.part) }
    guard local.count == controls.count,
      controls.allSatisfy({ p in
        local.filter { $0.part == p }.count == 1
      })
    else { throw ExitIssue.noOwner }
    if part.type == .navigationBar, let prior = background.first?.part {
      guard !part.identifier.isEmpty, part.identifier != prior.identifier else {
        throw ExitIssue.background
      }
    }
    for node in local {
      guard
        !local.contains(where: {
          $0.path != node.path && node.path.starts(with: $0.path)
        })
      else { throw ExitIssue.conflict }
    }
    // A remote subtree may be absent in app recursion. An observed conflicting
    // control or different typed owner still vetoes the live match.
    let root = try projection(app, deadline)
    var remaining = controls
    for node in root where relevant(node.part) {
      guard let index = remaining.firstIndex(of: node.part),
        !root.contains(where: {
          containerType($0.part) != nil && node.path.starts(with: $0.path) && $0.part != part
        })
      else { throw ExitIssue.conflict }
      remaining.remove(at: index)
    }
    guard !root.contains(where: { $0.part.type == .alert }),
      try checked(deadline, { app.descendants(matching: .any).matching(names).count == 2 })
    else { throw ExitIssue.conflict }
    return (scope, part)
  }

  @MainActor
  private func resolve(_ query: XCUIElementQuery, _ expected: Part, _ deadline: TimeInterval) throws
    -> XCUIElement
  {
    let matches = try elements(query, deadline)
    guard matches.count == 1, let handle = matches.first,
      try read(handle, deadline) == expected, try hit(handle, expected, deadline)
    else { throw ExitIssue.changed }
    return handle
  }

  // A pull is a distinct interaction. The blocked wrapper identifies an
  // exclusion zone, never an actionable target. All units are screen points.
  private struct Pull: Equatable {
    let sheet: CGRect
    let path: CGRect
    let header: Part
  }

  private func sheetState(
    _ field: Part, _ screen: CGRect, _ origin: TimeInterval
  ) throws -> (frame: CGRect, tick: Int) {
    let url = FileManager.default.temporaryDirectory.appendingPathComponent("MK16Live")
    guard let raw = try? String(contentsOf: url, encoding: .ascii), raw.utf8.count <= 256,
      let filename = field.field, document(field)
    else { throw ExitIssue.noSheet }
    let words = raw.split(separator: " ").map(String.init)
    let name = filename.hasSuffix(".jpg") ? String(filename.dropLast(4)) : filename
    let now = Int((uptime() - origin) * 1000)
    guard words.count == 8, let tick = Int(words[0]), tick >= 0, tick <= now, now - tick <= 1000,
      name.lowercased() == "mediakit-" + words[1].lowercased()
    else { throw ExitIssue.changed }
    let values = words.dropFirst(2).compactMap { Double($0) }
    guard values.count == 6, values.allSatisfy({ $0.isFinite && $0 >= 0 }),
      screen.origin == .zero, screen.width == values[0], screen.height == values[1],
      screen.width < screen.height
    else { throw ExitIssue.geometry }
    let frame = CGRect(x: values[2], y: values[3], width: values[4], height: values[5])
    guard !frame.isEmpty, screen.contains(frame) else { throw ExitIssue.geometry }
    return (frame, tick)
  }

  private func pullPath(
    _ sheet: CGRect, _ header: CGRect, _ left: CGRect, _ right: CGRect, _ field: CGRect
  ) throws -> CGRect {
    let rects = [sheet, header, left, right, field]
    guard rects.allSatisfy({ rect in
      rect.width > 0 && rect.height > 0
        && [rect.minX, rect.minY, rect.width, rect.height].allSatisfy(\.isFinite)
    }), sheet.contains(header), sheet.contains(left), header.contains(right),
      sheet.contains(field), header.minY - sheet.minY <= header.height,
      header.width >= sheet.width * 0.8, header.height >= 44, header.height <= 100,
      header.contains(CGPoint(x: left.midX, y: left.midY)),
      left.maxX < header.midX, header.midX < right.minX, field.minY >= header.maxY
    else { throw ExitIssue.geometry }
    // One central, clear vertical corridor. Reject a title, a menu or a
    // narrow gap instead of probing alternate points. Stay inside the bar.
    let path = CGRect(x: (left.maxX + right.minX) / 2 - 22, y: header.minY + 4,
                      width: 44, height: header.height - 8)
    guard header.contains(path), ![left, right, field].contains(where: {
      $0.insetBy(dx: -8, dy: -8).intersects(path)
    }) else { throw ExitIssue.conflict }
    return path
  }

  // A recursive snapshot can omit live controls. Treat every live role as
  // an obstruction, even if disabled or unnamed, unless it is the bar itself
  // or a positively identified structural ancestor. Never log this inventory.
  @MainActor
  private func clearPath(
    _ path: CGRect, screen: CGRect, app: XCUIApplication, bar: XCUIElement, owner: Part,
    wrapper: Part, save: Part, field: Part, deadline: TimeInterval, header: [Node]? = nil
  ) throws -> (app: Int, bar: Int) {
    // Include the permitted one-point screen mapping error, including edges.
    let region = path.insetBy(dx: -1, dy: -1)
    func touches(_ rect: CGRect) -> Bool {
      rect.minX <= region.maxX && rect.maxX >= region.minX
        && rect.minY <= region.maxY && rect.maxY >= region.minY
    }
    func valid(_ rect: CGRect) -> Bool {
      rect.size.width > 0 && rect.size.height > 0
        && [rect.minX, rect.maxX, rect.minY, rect.maxY].allSatisfy(\.isFinite)
    }

    // A snapshot may omit live descendants. Every node that it does
    // report must have an unambiguous counterpart in the live inventory.
    struct Member: Equatable {
      let part: Part
      let hittable: Bool
    }
    func distinct(_ parts: [Part]) -> Bool {
      for (i, p) in parts.enumerated() {
        if parts.prefix(i).contains(where: { other in
          if !p.identifier.isEmpty { return p.identifier == other.identifier }
          return other.identifier.isEmpty && p.type == other.type && p.label == other.label
        }) { return false }
      }
      return true
    }
    func handles(_ query: XCUIElementQuery, limit: Int, empty: Bool) throws -> [XCUIElement] {
      let n = try checked(deadline) { query.count }
      guard n <= limit, empty || n > 0 else { throw ExitIssue.unavailable }
      let items = try elements(query, deadline)
      guard items.count == n else { throw ExitIssue.changed }
      return items
    }
    var projections = [[Part]]()
    func inventory(
      _ query: XCUIElementQuery, limit: Int = 64, global: Bool = false, empty: Bool = false
    ) throws -> [Member] {
      var members = [Member]()
      for item in try handles(query, limit: limit, empty: empty) {
        let evidence = try projection(item, deadline)
        let nodes = evidence.map(\.part)
        guard let part = nodes.first, nodes.count <= 256, valid(part.frame),
          part.type != .any, part.type != .application, part.type != .alert,
          try checked(deadline, { item.frame == part.frame })
        else { throw ExitIssue.geometry }
        if nodes.count > 1 { projections.append(nodes) }
        let hittable = try checked(deadline) { item.isHittable }
        if touches(part.frame), part != owner {
          guard global, part.frame.contains(owner.frame), !relevant(part),
            part.type == .window || part.type == .sheet
              || (part.type == .other && part.label.isEmpty && part.identifier.isEmpty && !hittable),
            let barNode = evidence.first(where: { $0.part == owner }),
            evidence.contains(where: { $0.part == save && $0.path.starts(with: barNode.path) })
          else { throw ExitIssue.conflict }
          let nested = try elements(item.navigationBars.containing(savePredicate), deadline)
          guard nested.count == 1, let only = nested.first, try read(only, deadline) == owner
          else { throw ExitIssue.noOwner }
        }
        members.append(Member(part: part, hittable: hittable))
      }
      return members
    }

    // Rebind and match the live attributes one-to-one, ignoring order.
    // Walk backwards to revisit early entries last when the order is stable.
    func close(_ query: XCUIElementQuery, _ opening: [Member]) throws {
      var unchecked = opening
      let items = try handles(query, limit: opening.count, empty: opening.isEmpty)
      guard items.count == opening.count else { throw ExitIssue.changed }
      for item in items.reversed() {
        let current = Member(part: try read(item, deadline),
                             hittable: try checked(deadline) { item.isHittable })
        guard let index = unchecked.firstIndex(of: current) else { throw ExitIssue.changed }
        unchecked.remove(at: index)
      }
      guard unchecked.isEmpty else { throw ExitIssue.changed }
    }

    let root = try projection(app, deadline)
    let tree = try header ?? projection(bar, deadline)
    guard root.first?.part.type == .application, root.first?.part.frame == screen,
      tree.first?.part == owner, tree.filter({ $0.part == save }).count == 1,
      !tree.dropFirst().contains(where: { touches($0.part.frame) })
    else { throw ExitIssue.conflict }
    projections.append(root.dropFirst().map(\.part))
    projections.append(tree.map(\.part))

    let buttons = try inventory(app.buttons)
    let fields = try inventory(app.textFields)
    let children = try inventory(bar.descendants(matching: .any))
    let live = try inventory(app.descendants(matching: .any), limit: 256, global: true)
    let windows = try inventory(app.windows, global: true, empty: true)
    let parts = live.map(\.part)
    guard distinct(parts), projections.allSatisfy({ view in
      view.count <= parts.count && distinct(view) && view.allSatisfy { parts.contains($0) }
    }) else { throw ExitIssue.changed }

    func matches(_ observed: [Member], _ expected: [Member]) -> Bool {
      observed.count == expected.count && distinct(observed.map(\.part))
        && observed.allSatisfy { expected.contains($0) }
    }
    let barParts = tree.dropFirst().map(\.part)
    guard matches(buttons, live.filter { $0.part.type == .button }),
      matches(fields, live.filter { $0.part.type == .textField }),
      matches(windows, live.filter { $0.part.type == .window }),
      matches(children, live.filter { barParts.contains($0.part) }),
      children.allSatisfy({ !touches($0.part.frame) }),
      [owner, save, field].allSatisfy({ live.contains(Member(part: $0, hittable: true)) }),
      live.contains(Member(part: wrapper, hittable: false)),
      parts.filter({ named($0, exitNames + ["Save"]) }).count == 2,
      parts.filter({ document($0) }).count == 1
    else { throw ExitIssue.changed }

    try close(app.buttons, buttons)
    try close(app.textFields, fields)
    try close(bar.descendants(matching: .any), children)
    try close(app.windows, windows)
    try unobstructed(app, deadline)
    guard try checked(deadline, {
      app.frame == screen && XCUIDevice.shared.orientation == .portrait && app.keyboards.count == 0
    }) else { throw ExitIssue.changed }
    // End with a new global binding after the scoped reads. XCTest cannot
    // freeze the hierarchy between these observations and event delivery.
    try close(app.descendants(matching: .any), live)
    return (live.count, children.count)
  }

  @MainActor
  private func pullControl(
    _ app: XCUIApplication, _ wrapper: XCUIElement, _ exclusion: Part, _ save: Part,
    _ field: Part, _ background: [Node], _ origin: TimeInterval,
    _ deadline: TimeInterval, _ reading: inout Reading
  ) throws -> Control {
    guard reading.semantic == "cancel", reading.target == "0", exclusion.enabled,
      try checked(deadline, { XCUIDevice.shared.orientation == .portrait }),
      try checked(deadline, { app.keyboards.count == 0 }),
      try checked(deadline, { wrapper.buttons.count == 0 }),
      try checked(deadline, {
        app.descendants(matching: .any).matching(predicate(exitNames + ["Save"])).count == 2
      })
    else { throw ExitIssue.blockedWrapper }
    let screen = try checked(deadline) { app.frame }
    let sheet = try sheetState(field, screen, origin).frame
    let bars = try elements(app.navigationBars.containing(savePredicate), deadline)
    guard bars.count == 1, let bar = bars.first else { throw ExitIssue.noOwner }
    let tree = try projection(bar, deadline)
    guard let owner = tree.first?.part, owner.type == .navigationBar,
      try hit(bar, owner, deadline), !background.contains(where: { $0.part == owner }),
      !tree.contains(where: { $0.part.identifier == "saveJPEG" || named($0.part, ["MediaKit", "iCloud Drive"]) }),
      tree.filter({ $0.part == save }).count == 1
    else { throw ExitIssue.background }
    let path = try pullPath(sheet, owner.frame, exclusion.frame, save.frame, field.frame)
    do {
      _ = try clearPath(path, screen: screen, app: app, bar: bar, owner: owner,
                        wrapper: exclusion, save: save, field: field, deadline: deadline, header: tree)
    } catch {
      // Once an identified sheet fails exclusion, never poll past the obstacle.
      throw ExitIssue.unsafePath
    }
    guard try checked(deadline, { !wrapper.isHittable && wrapper.exists && bar.isHittable })
    else { throw ExitIssue.conflict }
    let witness = try resolve(bar.buttons.matching(savePredicate), save, deadline)
    let document = try resolve(app.textFields.matching(documentField), field, deadline)
    try unobstructed(app, deadline)
    guard try sheetState(field, screen, origin).frame == sheet else { throw ExitIssue.changed }
    reading.owner = "navigation"
    let selection = Selection(
      screen: screen, owner: reading.owner, ownerID: owner.identifier, frame: owner.frame,
      semantic: reading.semantic, target: exclusion, save: save, field: field,
      pull: Pull(sheet: sheet, path: path, header: owner))
    return Control(selection: selection, container: bar, target: wrapper,
                   witness: witness, field: document)
  }

  @MainActor
  private func performExit(
    _ control: Control, app: XCUIApplication, origin: TimeInterval, opened: Int, deadline: TimeInterval
  ) throws {
    func ms() -> Int { Int((uptime() - origin) * 1000) }
    guard let pull = control.selection.pull else {
      receipt("MKAct v=7 ms=\(ms())")
      guard uptime() < deadline, ms() - opened < 90_000 else { throw ExitIssue.deadlineAfter }
      control.target.tap()
      receipt("MKDone v=7 ms=\(ms())")
      return
    }
    let choice = control.selection
    let bar = choice.frame
    func anchor(_ y: CGFloat) throws -> XCUICoordinate {
      let point = CGPoint(x: pull.path.midX, y: y)
      let offset = CGVector(dx: (point.x - bar.minX) / bar.width, dy: (y - bar.minY) / bar.height)
      let coordinate = control.container.coordinate(withNormalizedOffset: offset)
      let mapped = coordinate.screenPoint
      guard abs(mapped.x - point.x) <= 1, abs(mapped.y - point.y) <= 1 else {
        throw ExitIssue.geometry
      }
      return coordinate
    }
    guard app.state == .runningForeground, XCUIDevice.shared.orientation == .portrait,
      app.navigationBars.containing(savePredicate).count == 1,
      app.otherElements.matching(predicate(exitNames)).count == 1,
      app.buttons.matching(savePredicate).count == 1, app.textFields.matching(documentField).count == 1,
      app.frame == choice.screen, app.alerts.count == 0, app.keyboards.count == 0,
      control.container.isHittable, !control.target.isHittable,
      control.witness.isHittable, control.field.isHittable,
      control.container.frame == bar, control.witness.frame == choice.save.frame,
      control.target.frame == choice.target.frame, control.field.frame == choice.field.frame,
      try read(control.field, deadline) == choice.field,
      try read(control.target, deadline) == choice.target,
      try checked(deadline, { app.buttons.matching(predicate(exitNames)).count == 0 })
    else { throw ExitIssue.finalMismatch }
    let recheck = ms()
    guard try read(control.container, deadline) == pull.header else { throw ExitIssue.finalMismatch }
    let pulse = try sheetState(choice.field, choice.screen, origin)
    guard pulse.frame == pull.sheet else { throw ExitIssue.changed }
    let time = ms()
    receipt("MKAct v=7 ms=\(time) pulse=\(pulse.tick)")
    // MKAct records intent. Repeat the complete exclusion pass after logging,
    // with no further XCTest activity writes between that pass and dispatch.
    let scan = ms()
    let limit = min(deadline, origin + Double(min(time + 250, recheck + 1000, pulse.tick + 1000)) / 1000)
    guard uptime() < limit else { throw ExitIssue.unsafePath }
    let start = try anchor(pull.path.minY)
    let end = try anchor(pull.path.maxY)
    let coverage: (app: Int, bar: Int)
    do {
      guard try checked(limit, {
        app.state == .runningForeground && XCUIDevice.shared.orientation == .portrait
          && app.keyboards.count == 0 && app.alerts.count == 0 && app.frame == choice.screen
          && control.container.isHittable && !control.target.isHittable
          && control.witness.isHittable && control.field.isHittable
      }) else { throw ExitIssue.finalMismatch }
      coverage = try clearPath(pull.path, screen: choice.screen, app: app, bar: control.container,
                               owner: pull.header, wrapper: choice.target, save: choice.save,
                               field: choice.field, deadline: limit)
    } catch {
      throw ExitIssue.unsafePath
    }
    let live = try sheetState(choice.field, choice.screen, origin)
    let sent = ms()
    guard live.frame == pull.sheet, live.tick >= pulse.tick,
      scan >= time, sent >= scan, sent - opened < 90_000, sent - time < 250,
      sent - recheck < 1000, sent - pulse.tick < 1000, uptime() < limit
    else { throw ExitIssue.unsafePath }
    // Geometry-derived user drag, never a tap on either edge control.
    start.press(forDuration: 0.05, thenDragTo: end, withVelocity: .fast, thenHoldForDuration: 0)
    receipt("MKDone v=7 ms=\(ms()) scan=\(scan) sent=\(sent) live=\(coverage.app) bar=\(coverage.bar)")
  }

  @MainActor
  private func sample(
    _ app: XCUIApplication, _ background: [Node], _ origin: TimeInterval,
    _ deadline: TimeInterval, _ reading: inout Reading
  ) throws -> Control {
    try unobstructed(app, deadline)
    let names = predicate(exitNames)
    let buttons = try elements(app.buttons.matching(names), deadline)
    reading.buttons = digit(buttons.count)
    let wrappers = try elements(app.otherElements.matching(names), deadline)
    reading.wrappers = digit(wrappers.count)
    guard buttons.count + wrappers.count <= 1 else { throw ExitIssue.duplicate }
    guard let target = buttons.first ?? wrappers.first else { throw ExitIssue.noTarget }
    let dismissal = try read(target, deadline)
    reading.semantic = meaning(dismissal)
    guard reading.semantic != "conflict", reading.semantic != "save",
      dismissal.type == (buttons.isEmpty ? .other : .button)
    else { throw ExitIssue.conflict }
    reading.target = bit(try hit(target, dismissal, deadline))

    // Measure document identity independently of interaction readiness.
    let saves = try elements(app.buttons.matching(savePredicate), deadline)
    let fields = try elements(app.textFields.matching(documentField), deadline)
    guard saves.count <= 1, fields.count <= 1 else { throw ExitIssue.duplicate }
    guard let save = saves.first, let field = fields.first else { throw ExitIssue.noDocument }
    let savePart = try read(save, deadline)
    let fieldPart = try read(field, deadline)
    guard savePart.type == .button, meaning(savePart) == "save" else { throw ExitIssue.conflict }
    guard document(fieldPart) else { throw ExitIssue.badField }
    reading.save = bit(try hit(save, savePart, deadline))
    reading.field = bit(try hit(field, fieldPart, deadline))
    guard reading.save == "1", reading.field == "1" else { throw ExitIssue.blockedDocument }
    guard !buttons.isEmpty else {
      guard reading.target == "0" else { throw ExitIssue.nonButton }
      return try pullControl(app, target, dismissal, savePart, fieldPart, background, origin,
                             deadline, &reading)
    }
    guard reading.target == "1" else { throw ExitIssue.blockedButton }
    guard !dismissal.frame.intersects(savePart.frame),
      !dismissal.frame.intersects(fieldPart.frame), !savePart.frame.intersects(fieldPart.frame)
    else { throw ExitIssue.geometry }
    let screen = try checked(deadline) { app.frame }
    let (scope, part) = try owner(
      app, [dismissal, savePart, fieldPart], background, screen, deadline)
    guard let kind = containerType(part) else { throw ExitIssue.noOwner }
    reading.owner = kind
    let witness = try resolve(scope.buttons.matching(savePredicate), savePart, deadline)
    let document = try resolve(scope.textFields.matching(documentField), fieldPart, deadline)
    let control = try resolve(scope.buttons.matching(names), dismissal, deadline)
    try unobstructed(app, deadline)
    let selection = Selection(
      screen: screen, owner: kind, ownerID: part.identifier, frame: part.frame,
      semantic: reading.semantic, target: dismissal, save: savePart, field: fieldPart)
    return Control(
      selection: selection, container: scope, target: control, witness: witness, field: document)
  }

  // One short read-only survey per unresolved presentation. A generic
  // ancestor that also contains the presenter is reported separately. Neither
  // result may flow into sample() or authorize a tap or gesture.
  @MainActor
  private func inspectBoundary(_ app: XCUIApplication, flow: String, origin: TimeInterval) {
    func ms() -> Int { Int((uptime() - origin) * 1000) }
    let start = ms()
    let deadline = uptime() + 10
    let names = predicate(exitNames)
    var flags = Array(repeating: "-", count: 10)
    var result = "complete"
    var child = "unknown"
    defer { journal("\(flow) probe \(start) \(ms()) \(result) \(flags.joined()) \(child)") }
    do {
      let wrapper = app.otherElements.matching(names)
      flags[0] = digit(try checked(deadline) { app.buttons.matching(names).count })
      flags[1] = digit(try checked(deadline) { wrapper.count })
      let children = try elements(wrapper.buttons, deadline)
      flags[2] = digit(children.count)
      if children.count == 1, let single = children.first {
        let part = try read(single, deadline)
        let namedExit = named(part, exitNames) && !named(part, ["Save"])
        let actionable = try hit(single, part, deadline)
        child = "button" + bit(namedExit) + bit(actionable)
      }
      flags[3] = digit(try checked(deadline) { app.navigationBars.buttons.matching(names).count })
      flags[4] = digit(try checked(deadline) { app.toolbars.buttons.matching(names).count })
      flags[5] = digit(try checked(deadline) { app.sheets.buttons.matching(names).count })
      let common = app.otherElements.containing(names).containing(savePredicate)
        .containing(.textField, identifier: nil)
      flags[6] = digit(try checked(deadline) { common.count })
      flags[7] = digit(
        try checked(deadline) {
          common.containing(.button, identifier: "saveJPEG").count
        })
      let root = try projection(app, deadline)
      flags[8] = digit(root.filter { named($0.part, exitNames) }.count)
      flags[9] = digit(root.filter { named($0.part, ["Save"]) || document($0.part) }.count)
    } catch {
      result = uptime() >= deadline ? "limit" : "unavailable"
    }
  }

  @MainActor
  private func dismissExport(_ app: XCUIApplication, background: [Node], origin: TimeInterval)
    -> Control?
  {
    func ms() -> Int { Int((uptime() - origin) * 1000) }
    let start = ms()
    let deadline = origin + Double(start + 90_000) / 1000
    receipt("MKDiscover v=7 ms=\(start)")
    journal("cancel open \(start)")
    var previous: Observation?
    var index = 0
    var lastEnd = start - 250
    var terminal = "deadlineBefore"
    defer { journal("cancel end \(index) \(ms()) \(terminal)") }
    while uptime() < deadline {
      let gap = lastEnd + 250 - ms()
      if gap > 0 {
        RunLoop.current.run(
          until: Date(timeIntervalSinceNow: max(0, min(Double(gap) / 1000, deadline - uptime()))))
        continue
      }
      index += 1
      var begin = ms()
      var reading = Reading()
      var kind = "trial"
      func record(_ reason: String, end: Int) {
        journal("cancel \(kind) \(index) \(begin) \(end) \(reason) \(reading.flags)")
      }
      do {
        let result = try sample(app, background, origin, deadline, &reading)
        lastEnd = ms()
        let choice = result.selection
        let current = Observation(start: begin, end: lastEnd, index: index, selection: choice)
        guard let first = previous, first.selection == choice else {
          record(previous == nil ? "first" : "shift", end: lastEnd)
          previous = current
          continue
        }
        record("repeat", end: lastEnd)
        kind = "fresh"
        begin = ms()
        reading = Reading()
        let final = try sample(app, background, origin, deadline, &reading)
        guard final.selection == choice else { throw ExitIssue.finalMismatch }
        let fresh = Observation(start: begin, end: ms(), index: index, selection: final.selection)
        record("verified", end: fresh.end)
        receipt(first.marker("first"))
        receipt(current.marker("second"))
        receipt(fresh.marker("fresh"))
        receipt("MKChosen v=7 i=\(index) route=\(choice.route)")
        receipt("MKExit v=7 route=\(choice.route) phase=selected")
        kind = "action"
        begin = ms()
        reading = Reading()
        let action = try sample(app, background, origin, deadline, &reading)
        let owner = try read(final.container, deadline)
        guard action.selection == choice, containerType(owner) == choice.owner,
          owner.enabled, owner.identifier == choice.ownerID, owner.frame == choice.frame,
          try checked(deadline, { app.frame == choice.screen }),
          try checked(deadline, { final.container.exists }),
          try read(final.witness, deadline) == choice.save,
          try checked(deadline, { final.witness.isHittable }),
          try read(final.field, deadline) == choice.field,
          try checked(deadline, { final.field.isHittable }),
          try read(final.target, deadline) == choice.target,
          try checked(deadline, { final.target.isHittable == (choice.pull == nil) }),
          try checked(deadline, { app.state == .runningForeground })
        else { throw ExitIssue.finalMismatch }
        try performExit(final, app: app, origin: origin, opened: start, deadline: deadline)
        terminal = choice.pull == nil ? "tapped" : "pulled"
        record(terminal, end: ms())
        return final
      } catch {
        let issue = (error as? ExitIssue) ?? .unavailable
        lastEnd = ms()
        record(issue.rawValue, end: lastEnd)
        if kind != "trial" || issue == .unsafePath || previous?.selection.pull != nil
          || uptime() >= deadline
        {
          terminal = issue.rawValue
          return nil
        }
        previous = nil
      }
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
    guard app.descendants(matching: .any).matching(predicate(exitNames + ["Save"])).count == 0,
      app.textFields.matching(documentField).count == 0,
      let before = try? projection(app, uptime() + 10),
      let background = try? baseline(before)
    else {
      XCTFail("Unverified exporter baseline")
      return
    }
    // Test-runner container rendezvous. Only a host-verified simulator may relay a sheet pulse.
    let waiting = FileManager.default.temporaryDirectory.appendingPathComponent("MK16Waiting")
    try Data("cancel".utf8).write(to: waiting, options: .withoutOverwriting)
    transition(app, "export", "presenter")
    launchSheet.tap()
    transition(app, "export", "tapped")
    guard let exit = dismissExport(app, background: background, origin: origin) else {
      inspectBoundary(app, flow: "cancel", origin: origin)
      hierarchy(app, "export")
      XCTFail("No verified Files dismissal route")
      return
    }
    let dismiss = exit.target
    let documentWitness = exit.witness
    XCTAssertTrue(dismiss.waitForNonExistence(timeout: 5))
    XCTAssertTrue(documentWitness.waitForNonExistence(timeout: 5))
    XCTAssertTrue(exit.field.waitForNonExistence(timeout: 5))
    XCTAssertTrue(exit.container.waitForNonExistence(timeout: 5))
    XCTAssertEqual(
      app.textFields.matching(NSPredicate(format: "value BEGINSWITH %@", "MediaKit-")).count, 0)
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
    let returned = Int((uptime() - origin) * 1000)
    receipt("MKExit v=7 route=\(exit.selection.route) phase=returned ms=\(returned)")
  }
}

#if targetEnvironment(simulator)
  extension MediaKitUITests {
    @MainActor
    func testSaveTwoLocalCopiesThroughFiles() throws {
      traceUI("MKBegin flow=save")
      let origin = uptime()
      let app = launch(SyntheticImage.heic, flow: "save", origin: origin)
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
        guard let save = localSave(app, enteredFolder: &enteredFolder)
        else { return }
        // A previous save's confirmation must disappear before a new one counts.
        XCTAssertFalse(confirmed.exists)
        guard save.isEnabled, save.isHittable, actionable(saveButtons(app)).count == 1,
          title(enteredFolder ? "MediaKit Local Test" : "On My iPhone", in: app)
        else {
          XCTFail("Expected writable On My iPhone destination")
          return
        }
        let opened = Int((uptime() - origin) * 1000)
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
        let returned = Int((uptime() - origin) * 1000)
        journal("save confirmed \(index + 1) \(opened) \(returned)")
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
