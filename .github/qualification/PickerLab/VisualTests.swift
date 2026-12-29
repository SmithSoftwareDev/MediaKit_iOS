import UIKit
import Vision
import XCTest

#if !DEBUG || !targetEnvironment(simulator)
  #error("Synthetic simulator observation only")
#endif

// Deliberately no action implementation for a picker control. XCTest receives classifications only.
final class VisualTests: XCTestCase {
  @MainActor func testSwiftVisibility() throws { try inspect("swiftVisual") }
  @MainActor func testUIKitVisibility() throws { try inspect("kitVisual") }

  private enum Stop: String, Error { case scope, reference, capture, vision, mapping, timing }
  private var now: Int { Int(ProcessInfo.processInfo.systemUptime * 1000) }

  private func event(_ mode: String, _ text: String) {
    XCTContext.runActivity(named: "MK11A[\(mode) \(text)]") { _ in }
  }

  @MainActor
  private func screen(_ app: XCUIApplication) throws -> CGRect {
    guard app.state == .runningForeground, app.alerts.count == 0,
      XCUIDevice.shared.orientation == .portrait
    else { throw Stop.scope }
    return app.frame
  }

  @MainActor
  private func capture(_ app: XCUIApplication, region: CGRect?) throws
    -> (ScreenMap, Literal, Literal, String, Int)
  {
    let frame = try screen(app)
    let before = now
    // All pixels and recognized strings expire with the enclosing autorelease pool.
    let image = XCUIScreen.main.screenshot().image
    let shot = now
    guard shot - before <= 3000, image.imageOrientation == .up, let cg = image.cgImage,
      let map = ScreenMap(frame, width: cg.width, height: cg.height, portrait: true),
      try screen(app) == frame
    else { throw Stop.capture }
    let request = VNRecognizeTextRequest()
    request.recognitionLevel = .accurate
    request.recognitionLanguages = ["en-US"]
    request.usesLanguageCorrection = false
    do {
      try VNImageRequestHandler(cgImage: cg, orientation: .up, options: [:]).perform([request])
    } catch {
      throw Stop.vision
    }
    guard let observations = request.results, observations.count <= 256 else { throw Stop.vision }
    var cancel = Literal("Cancel")
    var save = Literal("Save")
    for observation in observations {
      guard let top = observation.topCandidates(1).first,
        let box = map.project(observation.boundingBox)
      else { throw Stop.mapping }
      cancel.receive(top.string, confidence: top.confidence, box: box)
      save.receive(top.string, confidence: top.confidence, box: box)
    }
    let width = Int(frame.width)
    let height = Int(frame.height)
    guard
      let gray = CGContext(
        data: nil, width: width, height: height, bitsPerComponent: 8,
        bytesPerRow: width, space: CGColorSpaceCreateDeviceGray(),
        bitmapInfo: CGImageAlphaInfo.none.rawValue)
    else { throw Stop.capture }
    gray.draw(cg, in: frame)
    guard let ptr = gray.data?.assumingMemoryBound(to: UInt8.self) else { throw Stop.capture }
    let hint = withExtendedLifetime(gray) {
      Mark.classify(region, size: frame.size) { x, y in Int(ptr[y * width + x]) }
    }
    return (map, cancel, save, hint, shot)
  }

  @MainActor
  private func reference(_ app: XCUIApplication) throws -> (ScreenMap, Bool) {
    let first = app.staticTexts["referenceCancel"]
    let last = app.staticTexts["referenceSave"]
    let mark = app.images["referenceX"]
    guard first.waitForExistence(timeout: 12), last.exists else { throw Stop.reference }
    let a = first.frame
    let b = last.frame
    let r = mark.exists ? mark.frame : nil
    let (map, cancel, save, hint, shot) = try capture(app, region: r)
    guard let c = cancel.box, let s = save.box, map.calibrated(c, s, a, b),
      try screen(app) == map.screen, first.frame == a, last.frame == b,
      r == nil || (mark.exists && mark.frame == r),
      now - shot < 15_000
    else { throw Stop.reference }
    return (map, hint == "diagonal")
  }

  @MainActor
  private func control(_ app: XCUIApplication, saving: Bool) -> Control {
    let names = (saving ? ["Save"] : ["Cancel", "Close", "Dismiss"]) as NSArray
    let predicate = NSPredicate(format: "label IN %@ OR identifier IN %@", names, names)
    let buttons = app.buttons.matching(predicate)
    let wrappers = app.otherElements.matching(predicate)
    let b = buttons.count
    let w = wrappers.count
    if b + w == 0 { return Control(state: "none", frame: nil) }
    guard b + w == 1 else { return Control(state: "many", frame: nil) }
    let element = (b == 1 ? buttons : wrappers).firstMatch
    guard element.exists else { return Control(state: "changed", frame: nil) }
    let label = element.label
    let id = element.identifier
    let key = label.isEmpty ? id : label
    let allowed = saving ? ["Save"] : ["Cancel", "Close", "Dismiss"]
    let opposite = saving ? ["Cancel", "Close", "Dismiss"] : ["Save"]
    guard allowed.contains(key), !opposite.contains(id) else {
      return Control(state: "conflict", frame: nil)
    }
    if !saving && (key != "Cancel" || id == "Close" || id == "Dismiss") {
      return Control(state: "alternate", frame: element.frame)
    }
    let kind = b == 1 ? "button" : "wrapper"
    let state = !element.isEnabled ? "Disabled" : (element.isHittable ? "Hit" : "Blocked")
    return Control(state: kind + state, frame: element.frame)
  }

  @MainActor
  private func field(_ app: XCUIApplication, _ name: String) -> Control {
    let fields = app.textFields
    let count = fields.count
    guard count == 1 else { return Control(state: count == 0 ? "none" : "many", frame: nil) }
    let item = fields.firstMatch
    guard item.exists else { return Control(state: "changed", frame: nil) }
    let value = item.value as? String
    let matched = value == name || value == name + ".jpg"
    return Control(state: matched ? "bound" : "unbound", frame: item.frame)
  }

  @MainActor
  private func sample(_ app: XCUIApplication, map: ScreenMap, icon: Bool, name: String) throws
    -> (FrameReading, Int)
  {
    let exit = control(app, saving: false)
    let writer = control(app, saving: true)
    let filename = field(app, name)
    let (actual, cancel, save, hint, shot) = try capture(app, region: exit.frame)
    let keyboard = app.keyboards.firstMatch
    var blockers = [CGRect]()
    if keyboard.exists { blockers.append(keyboard.frame) }
    let open = app.buttons["open"]
    let discard = app.buttons["discard"]
    let occupied = (open.exists && open.isHittable) || (discard.exists && discard.isHittable)
    guard map == actual, try screen(app) == map.screen else { throw Stop.mapping }
    return (
      FrameReading(
        cancel: cancel, save: save, exit: exit, writer: writer, field: filename,
        mark: icon ? hint : "uncalibrated", blockers: blockers, occupied: occupied,
        screen: map.screen), shot
    )
  }

  @MainActor
  private func inspect(_ mode: String) throws {
    do {
      try measure(mode)
    } catch let reason as Stop {
      event(mode, "stop " + reason.rawValue)
      throw reason
    }
  }

  @MainActor
  private func measure(_ mode: String) throws {
    continueAfterFailure = false
    let token = UUID().uuidString
    // The random test-only correlation key stays inside the ephemeral result bundle.
    XCTContext.runActivity(named: "MK11A[\(mode) open \(token)]") { _ in event(mode, "schema") }
    let app = XCUIApplication()
    app.launchArguments = ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
    app.launchEnvironment = ["LAB_MODE": mode, "LAB_ID_1": token]
    app.launch()
    let (map, icon) = try autoreleasepool { try reference(app) }
    event(mode, "calibrated \(icon ? 1 : 0)")
    let proceed = app.buttons["referenceDone"]
    guard proceed.exists, proceed.isEnabled, proceed.isHittable else { throw Stop.reference }
    proceed.tap()
    let presenter = app.buttons["open"]
    guard presenter.waitForExistence(timeout: 8), presenter.isEnabled, presenter.isHittable,
      !app.staticTexts["referenceCancel"].exists, !app.staticTexts["referenceSave"].exists,
      !app.images["referenceX"].exists, app.textFields.count == 0,
      try screen(app) == map.screen
    else { throw Stop.scope }
    // Negative visual control after removing the reference panel.
    let blank = try autoreleasepool { try capture(app, region: nil) }
    guard blank.0 == map, blank.1.state == "none", presenter.isHittable else {
      throw Stop.reference
    }
    event(mode, "baseline")
    let start = now
    event(mode, "present \(start)")
    presenter.tap()
    // Wait for a useful observation, without making Save or a filename field mandatory.
    _ = app.buttons["Save"].waitForExistence(timeout: 12)
    // Preserve an independent text-only observation before live control queries.
    // It never counts toward the two corroborated samples.
    let pilot = try autoreleasepool { try capture(app, region: nil) }
    guard pilot.0 == map else { throw Stop.mapping }
    event(mode, "survey \(pilot.4) \(pilot.1.state) \(pilot.2.state)")
    var previous: FrameReading?
    var count = 0
    while now - start < 60_000 && count < 8 {
      let begin = now
      let (current, shot) = try autoreleasepool {
        try sample(app, map: map, icon: icon, name: "MediaKit-" + token)
      }
      let end = now
      let same = current.agrees(with: previous)
      count += 1
      event(mode, "frame \(count) \(begin) \(shot) \(end) \(same ? 1 : 0) " + current.record)
      guard end - start < 60_000 else { throw Stop.timing }
      if count >= 3 && same && current.save.state == "literal"
        && current.writer.relation(to: current.save) == "aligned"
      {
        break
      }
      previous = current
      RunLoop.current.run(until: Date(timeIntervalSinceNow: 0.35))
    }
    guard count >= 2, try screen(app) == map.screen else { throw Stop.scope }
    event(mode, "end \(count)")
    // The picker stays open. No hit, dismissal, retention or accessibility credit.
  }
}
