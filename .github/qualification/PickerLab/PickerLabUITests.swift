import XCTest

#if !DEBUG || !targetEnvironment(simulator)
  #error("Synthetic simulator experiment only")
#endif

final class PickerLabUITests: XCTestCase {
  @MainActor func testSwiftCancel() throws { try runPicker("swiftCancel") }
  @MainActor func testUIKitCancel() throws { try runPicker("kitCancel") }
  @MainActor func testSwiftSaves() throws { try runPicker("swiftSaves") }
  @MainActor func testUIKitSaves() throws { try runPicker("kitSaves") }

  private var clock: Int { Int(ProcessInfo.processInfo.systemUptime * 1000) }
  private let root = "On My iPhone"
  private let folder = "MediaKit Local Test"

  private func event(_ mode: String, _ index: Int, _ kind: String) {
    XCTContext.runActivity(named: "MK10A[\(mode) \(index) \(clock) \(kind)]") { _ in }
  }

  @MainActor
  private func hits(_ query: XCUIElementQuery) -> XCUIElement? {
    guard query.count == 1 else { return nil }
    let item = query.element
    return item.exists && item.isEnabled && item.isHittable ? item : nil
  }

  @MainActor
  private func title(_ app: XCUIApplication, _ text: String) -> Bool {
    let bars = app.navigationBars
    let label = NSPredicate(format: "label == %@", text)
    if bars.matching(identifier: text).count == 1 || bars.staticTexts.matching(label).count == 1 {
      return true
    }
    guard let item = hits(bars.buttons.matching(label)) else { return false }
    return item.frame.minX < app.frame.midX && item.frame.maxX > app.frame.midX
  }

  @MainActor
  private func measure(_ app: XCUIApplication, _ name: String, _ saving: Bool)
    -> (Exposure, XCUIElement?)
  {
    let names = ["Cancel", "Close", "Dismiss"] as NSArray
    let exit = NSPredicate(format: "label IN %@ OR identifier IN %@", names, names)
    let buttons = app.buttons.matching(exit)
    let wrappers = app.otherElements.matching(exit)
    let save = app.buttons.matching(NSPredicate(format: "label == 'Save' OR identifier == 'Save'"))
    let fields = app.textFields.matching(NSPredicate(format: "value BEGINSWITH 'MediaKit-'"))
    let field = hits(fields)?.value as? String
    let dismiss = hits(buttons)
    let write = hits(save)
    let reading = Exposure(
      cancel: buttons.count, wrapper: wrappers.count, children: wrappers.buttons.count,
      save: save.count, fields: fields.count, cancelHit: dismiss != nil,
      wrapperHit: hits(wrappers) != nil, saveHit: write != nil,
      boundField: field == name || field == name + ".jpg",
      clear: app.state == .runningForeground && app.alerts.count == 0
        && hits(app.buttons.matching(identifier: "open")) == nil)
    return (reading, saving ? write : dismiss)
  }

  private func reservedConflict(_ id: String, saving: Bool) -> Bool {
    saving ? ["Cancel", "Close", "Dismiss"].contains(id) : id == "Save"
  }

  @MainActor
  private func interact(
    _ app: XCUIApplication, _ mode: String, _ index: Int, _ name: String,
    entered: inout Bool
  ) throws {
    let saving = mode.hasSuffix("Saves")
    let limit = clock + 60_000
    var previous: (Exposure, String, CGRect, String, String)?
    var browsed = false
    var picked = false
    var seenRoot = false
    while clock < limit {
      let (current, item) = measure(app, name, saving)
      event(mode, index, "profile " + current.profile)
      let prior = previous
      previous = nil
      defer { RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.25)) }
      guard clock < limit, current.clear, current.boundField, current.fields == 1,
        current.save == 1
      else { continue }
      var site = "cancel"
      if saving {
        guard !title(app, "iCloud Drive") else { return XCTFail("Unexpected provider") }
        if entered && title(app, folder) {
          site = "folder"
        } else if title(app, root) {
          site = "root"
          if !current.saveHit && !entered {
            if !seenRoot {
              seenRoot = true
              continue
            }
            let row = NSPredicate(
              format: "label == %@ OR label BEGINSWITH %@", folder, folder + ",")
            let cells = app.cells.matching(row)
            let matches = cells.count == 0 ? app.staticTexts.matching(row) : cells
            if let directory = hits(matches), title(app, root), clock < limit {
              directory.tap()
              entered = true
            }
            continue
          }
        } else {
          let locations = app.staticTexts.matching(NSPredicate(format: "label == %@", root))
          if !picked, let local = hits(locations), clock < limit {
            local.tap()
            picked = true
          } else if !browsed && !picked && !entered && locations.count == 0 {
            let back = NSPredicate(
              format: "label IN %@", ["Back", "Browse", "Locations"] as NSArray)
            if let browse = hits(app.navigationBars.buttons.matching(back)), clock < limit {
              browse.tap()
              browsed = true
            }
          }
          continue
        }
      }
      guard current.allows(saving: saving), let item else { continue }
      let state = (current, site, item.frame, item.label, item.identifier)
      guard let prior, prior == state else {
        previous = state
        continue
      }
      let allowed = saving ? ["Save"] : ["Cancel", "Close", "Dismiss"]
      let (last, fresh) = measure(app, name, saving)
      guard let fresh, (last, site, fresh.frame, fresh.label, fresh.identifier) == state,
        !saving || (!title(app, "iCloud Drive") && title(app, site == "root" ? root : folder)),
        allowed.contains(fresh.label.isEmpty ? fresh.identifier : fresh.label),
        !reservedConflict(fresh.identifier, saving: saving),
        fresh.isEnabled, fresh.isHittable, clock < limit
      else { continue }
      event(mode, index, "tap " + site + " " + last.profile)
      guard clock < limit else { return XCTFail("Expired before interaction") }
      fresh.tap()
      event(mode, index, "sent")
      XCTAssertTrue(fresh.waitForNonExistence(timeout: 12))
      return
    }
    XCTFail("No stable, uniquely actionable semantic picker control")
  }

  @MainActor
  private func runPicker(_ mode: String) throws {
    continueAfterFailure = false
    XCTContext.runActivity(named: "MK10A[\(mode) 0 \(clock) open]") { _ in
      event(mode, 0, "schema")
    }
    let app = XCUIApplication()
    let saving = mode.hasSuffix("Saves")
    let names = [UUID().uuidString, UUID().uuidString]
    app.launchArguments = ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
    app.launchEnvironment = ["LAB_MODE": mode, "LAB_ID_1": names[0], "LAB_ID_2": names[1]]
    app.launch()
    let presenter = app.buttons["open"]
    let size = app.staticTexts["size"]
    XCTAssertTrue(presenter.waitForExistence(timeout: 15))
    let original = size.label
    XCTAssertGreaterThan(Int(original) ?? 0, 0)
    var entered = false
    for i in 1...(saving ? 2 : 1) {
      XCTAssertEqual(app.state, .runningForeground)
      XCTAssertTrue(presenter.isEnabled && presenter.isHittable)
      XCTAssertEqual(app.alerts.count, 0)
      let reserved = ["Cancel", "Close", "Dismiss", "Save"] as NSArray
      let query = NSPredicate(format: "label IN %@ OR identifier IN %@", reserved, reserved)
      XCTAssertEqual(app.descendants(matching: .any).matching(query).count, 0)
      XCTAssertEqual(app.textFields.count, 0)
      event(mode, i, "present")
      presenter.tap()
      try interact(app, mode, i, "MediaKit-" + names[i - 1], entered: &entered)
      let limit = clock + 15_000
      let status = app.staticTexts["outcome"]
      let permitted = saving ? ["saved"] : ["cancelled", "unconfirmed"]
      while clock < limit {
        if presenter.exists && presenter.isEnabled && presenter.isHittable
          && status.exists && permitted.contains(status.label)
        {
          break
        }
        RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.25))
      }
      XCTAssertTrue(presenter.exists && presenter.isEnabled && presenter.isHittable)
      XCTAssertEqual(app.state, .runningForeground)
      XCTAssertEqual(size.label, original)
      XCTAssertTrue(permitted.contains(status.label))
      XCTAssertEqual(app.textFields.count, 0)
      XCTAssertEqual(app.descendants(matching: .any).matching(query).count, 0)
      event(mode, i, "retained")
      if !saving {
        app.buttons["discard"].tap()
        XCTAssertTrue(app.staticTexts["empty"].waitForExistence(timeout: 5))
        XCTAssertFalse(presenter.exists)
        event(mode, i, "discarded")
      }
    }
    event(mode, 0, "end")
  }
}
