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
    survey(app, flow: "import", origin: origin)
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

  // Test-only document picker observations. Text, geometry and field values stay in memory.
  // CI8 diagnostics are observational. No element or decision travels from
  // these probes to the interaction path. Only finite categories leave memory.
  private struct Journal {
    let flow: String
    var count = 0

    mutating func emit(_ fields: String) {
      count += 1
      let body = "\(flow) \(count) \(fields)"
      print("MK8D[\(body)]")
      XCTContext.runActivity(named: "MK8A[\(body)]") { _ in }
    }
  }

  private final class ScanNote {
    var phase = "find"
    var counts = Array(repeating: "-", count: 5)
    var trees = [[Node]]()
    var outer = "-"
    var change = "-"
  }

  private func digit(_ n: Int) -> String { String(min(9, n)) }

  private func role(_ part: Part) -> String {
    switch part.type {
    case .navigationBar: return "N"
    case .toolbar: return "T"
    case .sheet: return "S"
    case .window: return "W"
    case .application: return "A"
    case .other: return "O"
    case .button: return "B"
    case .textField: return "F"
    case .staticText: return "L"
    case .alert: return "X"
    default: return "U"
    }
  }

  private func family(_ part: Part) -> String {
    let target = named(part, exitNames)
    let save = named(part, ["Save"])
    if target && save { return "X" }
    if target { return "D" }
    if save { return "S" }
    if part.type == .textField && relevant(part) { return "F" }
    return "U"
  }

  // Independent flags for changes in paths/roles, semantics, geometry,
  // enabled state and remaining attributes. No hashes of arbitrary text.
  private func delta(_ old: [Node], _ new: [Node]) -> String {
    if old == new { return "00000" }
    var flags = [old.count != new.count, false, false, false, false]
    for (a, b) in zip(old, new) where a != b {
      let x = a.part
      let y = b.part
      if a.path != b.path || x.type != y.type { flags[0] = true }
      if family(x) != family(y) { flags[1] = true }
      if x.frame != y.frame { flags[2] = true }
      if x.enabled != y.enabled { flags[3] = true }
      if x.label != y.label || x.identifier != y.identifier || x.field != y.field {
        flags[4] = true
      }
    }
    return flags.map { $0 ? "1" : "0" }.joined()
  }

  // All ancestry is computed within a single projection. A common window
  // or generic ancestor does not establish ownership.
  private func shape(_ nodes: [Node], _ background: [Node]) -> String {
    guard let root = nodes.first else { return "-" }
    let classification =
      nodes == background ? "B" : (nodes.contains { named($0.part, ["MediaKit"]) } ? "M" : "U")
    let controls = nodes.filter { relevant($0.part) }
    let targets = controls.filter { named($0.part, exitNames) }
    let documents = controls.filter { $0.part.type == .textField || named($0.part, ["Save"]) }
    func number(_ rows: [Node], _ type: XCUIElement.ElementType) -> Int {
      rows.filter { $0.part.type == type }.count
    }
    let counts: [Int] = [
      number(targets, .button), number(targets, .other), number(documents, .button),
      number(documents, .textField), number(documents, .other), number(nodes, .alert),
    ]
    var relation = "-"
    var overlap = "-"
    if let a = targets.first, let b = documents.first {
      let ancestor = nodes.last { a.path.starts(with: $0.path) && b.path.starts(with: $0.path) }
      relation = ancestor.map { role($0.part) } ?? "-"
      overlap = a.part.frame.intersects(b.part.frame) ? "1" : "0"
    }
    let shared = nodes.contains { parent in
      containerType(parent.part) != nil && !targets.isEmpty && !documents.isEmpty
        && controls.allSatisfy { $0.path.starts(with: parent.path) }
    }
    let contained = controls.allSatisfy {
      !$0.part.frame.isEmpty && root.part.frame.contains($0.part.frame)
    }
    let enabled = controls.allSatisfy { $0.part.enabled }
    let geometry = controls.isEmpty ? "--" : (contained ? "1" : "0") + (enabled ? "1" : "0")
    let tally = counts.map { digit($0) }.joined()
    let joint = shared ? "1" : "0"
    return "\(role(root.part))\(classification)\(tally)\(relation)\(overlap)\(joint)\(geometry)"
  }

  private func scanShape(_ note: ScanNote, _ background: [Node], _ previous: [[Node]]?) -> String {
    let trees = note.trees
    let structures = trees.map { shape($0, background) }.joined(separator: ".")
    var change = "-"
    if !trees.isEmpty, let previous, !previous.isEmpty {
      change =
        previous.count == trees.count
        ? zip(previous, trees).map { delta($0, $1) }.joined(separator: ".") : "count"
    }
    return
      "\(note.phase) \(note.counts.joined()) \(note.outer) \(structures.isEmpty ? "-" : structures) \(change) \(note.change)"
  }

  private func ancestry(_ part: Part, _ root: [Node]?) -> String {
    guard let root else { return "-" }
    let matches = root.filter { $0.part == part }
    guard matches.count == 1, let single = matches.first else {
      return matches.isEmpty ? "absent" : "many"
    }
    let parents = root.filter { single.path.starts(with: $0.path) && $0.path != single.path }
    guard !parents.isEmpty else { return "root" }
    let kinds = parents.map { role($0.part) }.suffix(8).joined()
    let scope = parents.last { containerType($0.part) != nil }
    let owner = scope.map { role($0.part) } ?? "-"
    let inside = scope.map { $0.part.frame.contains(part.frame) ? "1" : "0" } ?? "-"
    return "\(parents.count > 8 ? "+" : "")\(kinds).\(owner)\(inside)"
  }

  // The recursive app tree, semantic live query, window and individual
  // container subtrees are separate readings, never an atomic merged tree.
  @MainActor
  private func survey(
    _ app: XCUIApplication, flow: String, origin: TimeInterval, background: [Node] = [],
    reverse: Bool = false
  ) {
    func ms() -> Int { Int((uptime() - origin) * 1000) }
    var journal = Journal(flow: flow)
    let start = ms()
    let deadline = uptime() + (flow.hasPrefix("late") ? 20 : 12)
    journal.emit("open \(start)")
    var result = "ok"
    defer { journal.emit("end \(ms()) \(result)") }

    var root: [Node]?
    var last: [String: [Node]] = [:]
    let dismiss = predicate(exitNames)
    let field = NSPredicate(format: "value BEGINSWITH %@", "MediaKit-")
    func snapshot(_ element: XCUIElement, key: String) throws {
      let begin = ms()
      var tree = [Node]()
      do {
        tree = try projection(element, deadline)
      } catch {
        journal.emit("tree \(begin) \(ms()) \(key) - -")
        throw error
      }
      let prior = last[key].map { delta($0, tree) } ?? "-"
      last[key] = tree
      if key == "R" { root = tree }
      journal.emit("tree \(begin) \(ms()) \(key) \(shape(tree, background)) \(prior)")
    }

    func live() throws {
      let all = app.descendants(matching: .any)
      let queries = [
        ("any", all.matching(predicate(exitNames + ["Save"]))),
        ("field", app.textFields.matching(field)),
      ]
      for (kind, query) in queries {
        let begin = ms()
        let matches = try elements(query, deadline)
        journal.emit("live \(begin) \(ms()) \(kind) \(digit(matches.count))")
        for (index, control) in matches.prefix(6).enumerated() {
          let tick = ms()
          let before = try projection(control, deadline)
          guard let part = before.first?.part else { throw ExitIssue.unavailable }
          let hit = try checked(deadline) { control.isHittable }
          let after = try projection(control, deadline)
          let bits = [part.enabled, !part.frame.isEmpty, hit].map { $0 ? "1" : "0" }.joined()
          let children = before.dropFirst().filter { $0.part.type == .button }
          let category = role(part) + family(part) + bits + digit(children.count)
          journal.emit(
            "node \(tick) \(ms()) \(kind) \(index) \(category) \(ancestry(part, root)) \(delta(before, after))"
          )
        }
      }
    }

    func branches() throws {
      let scopes = [
        ("N", app.navigationBars), ("T", app.toolbars), ("S", app.sheets), ("W", app.windows),
      ]
      for (role, query) in scopes {
        let begin = ms()
        let matches = try elements(query, deadline)
        journal.emit("list \(begin) \(ms()) \(role) \(digit(matches.count))")
        for (index, control) in matches.prefix(4).enumerated() {
          let key = "\(role)\(index)"
          try snapshot(control, key: key)
          let tick = ms()
          let all = control.descendants(matching: .any)
          let targets = try checked(deadline) { all.matching(dismiss).count }
          let saves = try checked(deadline) { all.matching(savePredicate).count }
          let fields = try checked(deadline) { control.textFields.matching(field).count }
          let counts = [targets, saves, fields].map(digit).joined()
          journal.emit("scope \(tick) \(ms()) \(key) \(counts)")
        }
      }
    }

    // Preserve completed subreads on an unavailable AX element. Reverse the
    // expensive query order on the second read to expose order effects.
    let operations: [() throws -> Void] = [
      { try snapshot(app, key: "R") }, reverse ? branches : live,
      reverse ? live : branches, { try snapshot(app, key: "R") },
    ]
    for (index, operation) in operations.enumerated() {
      do {
        try operation()
      } catch {
        let expired = uptime() >= deadline
        let reason = expired ? "limit" : "unavailable"
        journal.emit("fault \(ms()) \(index) \(reason)")
        result = "partial"
        if expired { break }
      }
    }
  }

  private enum ExitIssue: String, Error {
    case baseline, inactive, alert, presenter, unavailable, noOwner, multipleOwner, foreignBar
    case noTarget, duplicate, conflict, noWitness, geometry, changed, unhittable
    case deadlineBefore, deadlineAfter, finalMismatch
  }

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

  private struct Selection: Equatable {
    let screen: CGRect
    let chain: [Node]
    let titles: [Node]
    let owner: String
    let route: String
    let semantic: String
    let target: Node
    let wrapper: Node?
    let documents: [Node]

    var witness: String { documents[0].part.type == .button ? "save" : "field" }
  }

  private struct Control {
    let selection: Selection
    let container: XCUIElement
    let outer: XCUIElement
    let before: [Node]
    let context: [Node]
    let scopeCounts: [Int]
    let target: XCUIElement
    let witness: XCUIElement
  }

  private struct Observation {
    let start: Int
    let end: Int
    let index: Int
    let selection: Selection

    func marker(_ stage: String) -> String {
      let scope = "owner=\(selection.owner) route=\(selection.route) witness=\(selection.witness)"
      let proof =
        "semantic=\(selection.semantic) unique=1 same=1 active=1 alerts=0 presenter=0 hit=11 conflict=0"
      return "MKScope v=7 stage=\(stage) i=\(index) from=\(start) to=\(end) \(scope) \(proof)"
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

  // All path comparisons are inside one snapshot. A generic window is never a picker.
  private func select(_ tree: [Node], on screen: CGRect) throws -> Selection {
    guard let root = tree.first, containerType(root.part) != nil else { throw ExitIssue.noOwner }
    guard !tree.contains(where: { $0.part.type == .alert }) else { throw ExitIssue.alert }
    guard
      !tree.contains(where: {
        named($0.part, ["MediaKit"])
          || $0.part.identifier == "saveJPEG"
          || named($0.part, ["iCloud Drive"])
            && ($0.part.type == .navigationBar || $0.part.type == .staticText)
      })
    else { throw ExitIssue.conflict }
    let controls = tree.filter { relevant($0.part) }
    let buttons = controls.filter { $0.part.type == .button && named($0.part, exitNames) }
    let wrappers = controls.filter { $0.part.type == .other }
    guard buttons.count <= 1, wrappers.count <= 1 else { throw ExitIssue.duplicate }
    guard let semantic = buttons.first ?? wrappers.first else { throw ExitIssue.noTarget }
    let names = exitNames.filter { named(semantic.part, [$0]) }
    guard names.count == 1, let name = names.first,
      semantic.part.label.isEmpty || semantic.part.label == name,
      !named(semantic.part, ["Save"])
    else { throw ExitIssue.conflict }
    let wrapper = wrappers.first
    var target = semantic
    var route = "button"
    if let wrapper {
      let children = tree.filter { $0.path.starts(with: wrapper.path) && $0.part.type == .button }
      guard children.count <= 1, wrapper.part.enabled, !named(wrapper.part, ["Save"]),
        exitNames.filter({ named(wrapper.part, [$0]) }) == [name],
        wrapper.part.label.isEmpty || wrapper.part.label == name
      else { throw ExitIssue.conflict }
      if let button = buttons.first {
        guard children == [button] else { throw ExitIssue.duplicate }
      } else if let child = children.first {
        guard child.part.label.isEmpty && child.part.identifier.isEmpty else {
          throw ExitIssue.conflict
        }
        target = child
        route = "child"
      } else {
        route = "wrapper"
      }
      guard wrapper.part.frame.contains(target.part.frame) else { throw ExitIssue.geometry }
    }
    let saves = controls.filter { $0.part.type == .button && named($0.part, ["Save"]) }
    let fields = controls.filter { $0.part.type == .textField }
    guard saves.count <= 1, fields.count <= 1 else { throw ExitIssue.duplicate }
    if let save = saves.first {
      guard !named(save.part, exitNames), save.part.label.isEmpty || save.part.label == "Save"
      else { throw ExitIssue.conflict }
    }
    if let field = fields.first {
      guard let value = field.part.field,
        value.range(
          of: #"^MediaKit-[A-Fa-f0-9]{8}(-[A-Fa-f0-9]{4}){3}-[A-Fa-f0-9]{12}(\.jpg)?$"#,
          options: .regularExpression) != nil
      else { throw ExitIssue.conflict }
    }
    let documents = saves + fields
    guard !documents.isEmpty else { throw ExitIssue.noWitness }
    let evidence = [target] + documents
    let chain = tree.filter { containerType($0.part) != nil }
    guard chain.filter({ $0.part.type == .sheet }).count <= 1,
      chain.allSatisfy({ node in
        evidence.contains(where: { $0.path.starts(with: node.path) })
          && chain.allSatisfy { $0.path.starts(with: node.path) || node.path.starts(with: $0.path) }
      }),
      let owner = chain.last(where: { node in
        evidence.allSatisfy { $0.path.starts(with: node.path) }
      }),
      let kind = containerType(owner.part)
    else { throw ExitIssue.multipleOwner }
    let frame = owner.part.frame
    guard owner.part.enabled, !frame.isEmpty, screen.contains(frame),
      evidence.allSatisfy({
        $0.part.enabled && !$0.part.frame.isEmpty && frame.contains($0.part.frame)
      }),
      documents.allSatisfy({ document in
        !document.part.frame.intersects(target.part.frame)
          && !document.path.starts(with: (wrapper ?? target).path)
          && !document.path.starts(with: target.path)
          && !target.path.starts(with: document.path)
      })
    else { throw ExitIssue.geometry }
    let titles = tree.filter { node in
      node.part.type == .staticText
        && chain.contains { $0.part.type == .navigationBar && node.path.starts(with: $0.path) }
    }
    return Selection(
      screen: screen, chain: chain, titles: titles, owner: kind, route: route,
      semantic: name.lowercased(),
      target: target, wrapper: wrapper, documents: documents)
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
  private func resolve(
    _ query: XCUIElementQuery, _ expected: Part, _ deadline: TimeInterval, _ note: ScanNote
  ) throws
    -> XCUIElement
  {
    let matches = try elements(query, deadline)
    guard matches.count == 1, let control = matches.first else { throw ExitIssue.duplicate }
    let current = try projection(control, deadline)
    guard current.first?.part == expected else {
      note.change = delta([Node(path: [], part: expected)], Array(current.prefix(1)))
      throw ExitIssue.changed
    }
    guard try checked(deadline, { control.isHittable }) else { throw ExitIssue.unhittable }
    return control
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

  @MainActor
  private func verifyContext(
    _ app: XCUIApplication, tree: [Node], background: [Node],
    owner: Node, deadline: TimeInterval, note: ScanNote
  ) throws -> [Node] {
    let field = NSPredicate(format: "value BEGINSWITH %@", "MediaKit-")
    // A second matching control anywhere, even a disabled look-alike, is ambiguous.
    let allNames = predicate(exitNames + ["Save"])
    let controls = tree.filter { relevant($0.part) }
    let queries: [(XCUIElement.ElementType, XCUIElementQuery)] = [
      (.button, app.buttons.matching(allNames)), (.other, app.otherElements.matching(allNames)),
      (.textField, app.textFields.matching(field)),
    ]
    if note.phase != "action" { note.phase = "counts" }
    for (kind, query) in queries {
      let expected = controls.filter { $0.part.type == kind }
      guard try checked(deadline, { query.count == expected.count }) else {
        throw ExitIssue.conflict
      }
    }
    // Root recursion can omit remote nodes. Positive contradictions must never
    // override the scoped read. A partial tree alone can never qualify a route.
    if note.phase != "action" { note.phase = "root" }
    let root = try projection(app, deadline)
    var known = (tree + background).map { $0.part }
    for node in root {
      if node.part.type == .alert { throw ExitIssue.alert }
      if relevant(node.part) || containerType(node.part) != nil {
        guard let match = known.firstIndex(of: node.part) else { throw ExitIssue.conflict }
        known.remove(at: match)
        if relevant(node.part) {
          let parents = root.filter {
            containerType($0.part) != nil && node.path.starts(with: $0.path)
          }
          if !parents.isEmpty && !parents.contains(where: { $0.part == owner.part }) {
            throw ExitIssue.conflict
          }
        }
      }
    }
    return root.filter { relevant($0.part) || containerType($0.part) != nil }
  }

  @MainActor
  private func sample(
    _ app: XCUIApplication, background: [Node], deadline: TimeInterval,
    bars: inout Int, note: ScanNote = ScanNote()
  ) throws -> Control {
    let dismiss = predicate(exitNames)
    let found = try checked(deadline) { app.buttons.matching(dismiss).count }
    note.counts[0] = digit(found)
    guard found <= 1 else { throw ExitIssue.duplicate }
    if found == 0 {
      let wrappers = try checked(deadline) { app.otherElements.matching(dismiss).count }
      note.counts[1] = digit(wrappers)
      guard wrappers > 0
      else { throw ExitIssue.noTarget }
    }
    try unobstructed(app, deadline)
    note.phase = "containers"
    let screen = try checked(deadline) { app.frame }
    let navigation = try elements(app.navigationBars, deadline)
    bars = min(2, navigation.count)
    note.counts[2] = digit(navigation.count)
    let tools = try elements(app.toolbars, deadline)
    note.counts[3] = digit(tools.count)
    let sheets = try elements(app.sheets, deadline)
    note.counts[4] = digit(sheets.count)
    guard sheets.count <= 1, navigation.count + tools.count <= 4 else {
      throw ExitIssue.multipleOwner
    }

    // A complete positive live subtree is mandatory even if root recursion is sparse.
    // Exclude only the exact pre-presentation MediaKit bar, at most once.
    var excluded = false
    var scopes = [(element: XCUIElement, nodes: [Node])]()
    note.phase = "project"
    for element in sheets + navigation + tools {
      let nodes = try projection(element, deadline)
      note.trees.append(nodes)
      if !background.isEmpty && nodes == background {
        guard !excluded else { throw ExitIssue.foreignBar }
        excluded = true
      } else {
        scopes.append((element, nodes))
      }
    }
    note.phase = "outer"
    guard let outer = scopes.max(by: { $0.nodes.count < $1.nodes.count }) else {
      throw ExitIssue.noOwner
    }
    let tree = outer.nodes
    note.outer = note.trees.firstIndex(where: { $0 == tree }).map { String($0) } ?? "-"
    note.phase = "select"
    let chosen = try select(tree, on: screen)
    note.phase = "pair"
    var handles = [XCUIElement]()
    var remaining = scopes
    for node in chosen.chain {
      let branch = subtree(tree, at: node.path)
      let indices = remaining.indices.filter { remaining[$0].nodes == branch }
      if indices.count != 1,
        let candidate = remaining.first(where: {
          $0.nodes.first?.part.type == node.part.type
        })
      {
        note.change = delta(branch, candidate.nodes)
      }
      guard indices.count == 1, let index = indices.first else { throw ExitIssue.multipleOwner }
      handles.append(remaining.remove(at: index).element)
    }
    note.phase = "leftover"
    guard remaining.isEmpty else { throw ExitIssue.foreignBar }
    guard
      let index = chosen.chain.lastIndex(where: { node in
        ([chosen.target] + chosen.documents).allSatisfy { $0.path.starts(with: node.path) }
      })
    else { throw ExitIssue.noOwner }
    let owner = handles[index]
    let targetQuery: XCUIElementQuery
    switch chosen.route {
    case "button": targetQuery = owner.buttons.matching(dismiss)
    case "child": targetQuery = owner.otherElements.matching(dismiss).buttons
    default: targetQuery = owner.otherElements.matching(dismiss)
    }
    let field = NSPredicate(format: "value BEGINSWITH %@", "MediaKit-")
    var witnesses = [XCUIElement]()
    note.phase = "witness"
    for node in chosen.documents {
      let query =
        node.part.type == .button
        ? owner.buttons.matching(savePredicate) : owner.textFields.matching(field)
      witnesses.append(try resolve(query, node.part, deadline, note))
    }

    note.phase = "context"
    let context = try verifyContext(
      app, tree: tree, background: background, owner: chosen.chain[index], deadline: deadline,
      note: note)
    note.phase = "target"
    let target = try resolve(targetQuery, chosen.target.part, deadline, note)
    try unobstructed(app, deadline)
    note.phase = "compare"
    let after = try projection(outer.element, deadline)
    note.change = delta(tree, after)
    guard after == tree, try checked(deadline, { app.frame == screen }),
      try checked(deadline, { target.isHittable }), let witness = witnesses.first
    else { throw ExitIssue.changed }
    return Control(
      selection: chosen, container: owner, outer: outer.element, before: tree, context: context,
      scopeCounts: [navigation.count, tools.count, sheets.count], target: target, witness: witness)
  }

  @MainActor
  private func dismissExport(_ app: XCUIApplication, background: [Node], origin: TimeInterval)
    -> Control?
  {
    func ms() -> Int { Int((uptime() - origin) * 1000) }
    let start = ms()
    let deadline = origin + Double(start + 90_000) / 1000
    receipt("MKDiscover v=7 ms=\(start)")
    var journal = Journal(flow: "cancel")
    journal.emit("open \(start)")
    var index = 0
    var outcome = "unresolved"
    var boundary = "deadlineBefore"
    defer { journal.emit("end \(ms()) \(outcome) \(index) \(boundary)") }
    var prior: [[Node]]?
    func capture(_ note: ScanNote, _ i: Int, _ kind: String, _ begin: Int, _ reason: String) {
      let signature = scanShape(note, background, prior)
      journal.emit("scan \(begin) \(ms()) \(i) \(kind) \(reason) \(signature)")
      prior = note.trees
    }
    var previous: Observation?
    var lastEnd = start - 250
    var lastReason = ""
    var bars = -1
    func report(_ reason: String, _ begin: Int, stop: Bool) {
      let event = stop ? "stop" : "observe"
      let flags = "reason=\(reason) bars=\(bars) active=\(app.state == .runningForeground ? 1 : 0)"
      traceUI("MKScan v=7 event=\(event) i=\(index) from=\(begin) to=\(ms()) \(flags)")
    }
    while uptime() < deadline {
      let gap = lastEnd + 250 - ms()
      if gap > 0 {
        RunLoop.current.run(
          until: Date(timeIntervalSinceNow: max(0, min(Double(gap) / 1000, deadline - uptime()))))
        continue
      }
      index += 1
      let begin = ms()
      bars = -1
      var note = ScanNote()
      var sampledAt = begin
      var verifying = false
      do {
        let observed = try sample(
          app, background: background, deadline: deadline, bars: &bars, note: note)
        lastEnd = ms()
        let choice = observed.selection
        let current = Observation(start: begin, end: lastEnd, index: index, selection: choice)
        guard let first = previous, first.selection == choice else {
          capture(note, index, "trial", begin, previous == nil ? "first" : "shift")
          previous = current
          report(lastReason == "matched" ? "changed" : "first", begin, stop: false)
          lastReason = "matched"
          continue
        }

        capture(note, index, "trial", begin, "repeat")
        note = ScanNote()
        verifying = true
        let check = ms()
        sampledAt = check
        let final = try sample(
          app, background: background, deadline: deadline, bars: &bars, note: note)
        note.phase = "decision"
        guard final.selection == choice else { throw ExitIssue.finalMismatch }
        let fresh = Observation(start: check, end: ms(), index: index, selection: final.selection)
        note.phase = "action"
        receipt(first.marker("first"))
        receipt(current.marker("second"))
        receipt(fresh.marker("fresh"))
        receipt("MKChosen v=7 i=\(index) route=\(choice.route)")
        receipt("MKExit v=7 route=\(choice.route) phase=selected")
        try unobstructed(app, deadline)
        let counts = try [
          checked(deadline, { app.navigationBars.count }),
          checked(deadline, { app.toolbars.count }), checked(deadline, { app.sheets.count }),
        ]
        guard counts == final.scopeCounts,
          let owner = choice.chain.last(where: { node in
            ([choice.target] + choice.documents).allSatisfy { $0.path.starts(with: node.path) }
          }),
          try verifyContext(
            app, tree: final.before, background: background, owner: owner, deadline: deadline,
            note: note)
            == final.context,
          try checked(deadline, { final.container.exists }),
          try projection(final.outer, deadline) == final.before,
          try projection(final.witness, deadline).first?.part == choice.documents.first?.part,
          try checked(deadline, { final.witness.isHittable }),
          try projection(final.target, deadline).first?.part == choice.target.part,
          try checked(deadline, { final.target.isHittable }),
          try checked(deadline, { app.state == .runningForeground })
        else { throw ExitIssue.finalMismatch }
        receipt("MKAct v=7 ms=\(ms())")
        guard uptime() < deadline, ms() - start < 90_000 else { throw ExitIssue.deadlineAfter }
        final.target.tap()
        receipt("MKDone v=7 ms=\(ms())")
        capture(note, index, "fresh", sampledAt, "tapped")
        boundary = "tapped"
        outcome = "interacted"
        return final
      } catch {
        let issue = (error as? ExitIssue) ?? .unavailable
        capture(note, index, verifying ? "fresh" : "trial", sampledAt, issue.rawValue)
        let stop = verifying || uptime() >= deadline
        if stop || lastReason != issue.rawValue || previous != nil {
          report(issue.rawValue, begin, stop: stop)
        }
        if stop { boundary = issue.rawValue }
        if stop { return nil }
        lastReason = issue.rawValue
        lastEnd = ms()
        previous = nil
      }
    }
    report(ExitIssue.deadlineBefore.rawValue, start, stop: true)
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
  private func localSave(
    _ app: XCUIApplication, enteredFolder: inout Bool, flow: String, origin: TimeInterval
  ) -> XCUIElement? {
    let root = "On My iPhone"
    let folder = "MediaKit Local Test"
    let save = saveButtons(app)
    guard save.element(boundBy: 0).waitForExistence(timeout: 10) else {
      traceSheet(app, flow: "save")
      XCTFail("Missing Files save action")
      return nil
    }
    // The save action may enter the tree before Files restores its directory.
    survey(app, flow: flow, origin: origin)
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
    guard let before = try? projection(app, uptime() + 10),
      let background = try? baseline(before)
    else {
      XCTFail("Unverified exporter baseline")
      return
    }
    transition(app, "export", "presenter")
    launchSheet.tap()
    transition(app, "export", "tapped")
    guard let exit = dismissExport(app, background: background, origin: origin) else {
      survey(app, flow: "late1", origin: origin, background: background)
      survey(app, flow: "late2", origin: origin, background: background, reverse: true)
      hierarchy(app, "export")
      XCTFail("The Files export sheet did not present a unique dismissal control")
      return
    }
    let dismiss = exit.target
    let documentWitness = exit.witness
    XCTAssertTrue(dismiss.waitForNonExistence(timeout: 5))
    XCTAssertTrue(documentWitness.waitForNonExistence(timeout: 5))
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
        guard let save = localSave(app, enteredFolder: &enteredFolder, flow: flow, origin: origin)
        else { return }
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
