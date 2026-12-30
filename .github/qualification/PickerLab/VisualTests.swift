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

  private enum Stop: String, Error {
    case scope, anchors, reference, capture, imageOrientation, vision, mapping, timing
  }
  private var now: Int { Int(ProcessInfo.processInfo.systemUptime * 1000) }

  private var cost: CaptureCost?
  private var profiles = [String]()
  private var writes = (count: 0, total: 0, peak: 0)

  private func event(_ mode: String, _ text: String) {
    let start = now
    XCTContext.runActivity(named: "MK14A[\(mode) \(text)]") { _ in }
    let ms = now - start
    cost?.activities += ms
    writes = (writes.count + 1, writes.total + ms, max(writes.peak, ms))
  }

  @MainActor
  private func timed<T>(_ part: CaptureCost.Part, _ query: String = "",
                        _ operation: () throws -> T) rethrows -> T {
    let start = now
    defer { cost?.add(part, now - start, query: query) }
    return try operation()
  }

  private func finish(_ end: Int, complete: Bool = true) {
    if let cost { profiles.append(cost.record(end: end, complete: complete)) }
    cost = nil
  }

  @MainActor
  @discardableResult
  private func checkpoint(_ window: StartupWindow?, _ mode: String, _ phase: String) throws -> Int {
    guard let window else { return now }
    let decision = window.admit(finish: phase == "handoff")
    guard decision.accepted else {
      event(mode, "expired \(phase) \(window.origin) \(decision.stamp)")
      throw Stop.scope
    }
    return decision.stamp
  }

  @MainActor
  private func screen(_ app: XCUIApplication, _ mode: String, _ site: String,
                      expected: CGRect? = nil, window: StartupWindow? = nil) throws -> CGRect {
    let launch = site == "launch"
    guard launch == (window != nil) else { throw Stop.scope }
    let start = window?.origin ?? now
    let prior = writes.total
    defer {
      // Scope calls can emit activities. Account for that time only in the journal column.
      if !launch { cost?.add(.scope, now - start - (writes.total - prior)) }
    }
    var anchor = expected
    var previousClear = false
    var previousEnd = start
    for index in 1...(launch ? 10 : 1) {
      let sampled = try checkpoint(window, mode, "poll")
      let begin = index == 1 ? start : sampled
      guard index == 1 || begin - previousEnd >= 200 else { throw Stop.timing }
      // Sample independently. Never query a terminated process or try to clear an alert.
      let first = app.state
      try checkpoint(window, mode, "first")
      var alert: Bool?
      if first != .notRunning {
        let alerts = app.alerts
        try checkpoint(window, mode, "alerts")
        alert = alerts.count != 0
        try checkpoint(window, mode, "count")
      }
      let direction: ScopeReading.Direction
      let device = XCUIDevice.shared
      try checkpoint(window, mode, "device")
      switch device.orientation {
      case .portrait: direction = .portrait
      case .unknown: direction = .unknown
      case .portraitUpsideDown: direction = .inverted
      case .landscapeLeft, .landscapeRight: direction = .landscape
      case .faceUp, .faceDown: direction = .flat
      @unknown default: direction = .other
      }
      try checkpoint(window, mode, "orientation")
      let frame = first == .runningForeground ? app.frame : .zero
      try checkpoint(window, mode, "frame")
      let last = app.state
      let state: ScopeReading.App
      if first == .notRunning || last == .notRunning { state = .stopped }
      else if first != last { state = .changed }
      else { state = first == .runningForeground ? .foreground : .pending }

      let reading = ScopeReading(app: state, alert: alert, direction: direction,
                                 frame: frame, expected: anchor)
      let end = try checkpoint(window, mode, "last")
      let decision = reading.decide(launch: launch, index: index, elapsed: end - start,
                                    previousClear: previousClear)
      if launch || site.hasPrefix("ref") || decision != .ready {
        event(mode, "scope \(site) \(index) \(begin) \(end) \(reading.record) \(decision.rawValue)")
      }
      switch decision {
      case .reject, .limit, .deadline: throw Stop.scope
      case .ready:
        try checkpoint(window, mode, "activity")
        return frame
      case .wait:
        let recorded = try checkpoint(window, mode, "activity")
        previousEnd = end
        // Unknown orientation breaks the streak but cannot hide a change in foreground geometry.
        if anchor == nil && reading.geometry == "valid" { anchor = frame }
        previousClear = reading.clear
        let remaining = StartupWindow.milliseconds - (recorded - start)
        let pause = Double(min(250, remaining)) / 1000
        RunLoop.current.run(until: Date(timeIntervalSinceNow: pause))
      }
    }
    throw Stop.scope
  }

  @MainActor
  private func capture(_ app: XCUIApplication, _ mode: String, _ stage: String,
                       expected: CGRect, region: CGRect?, writer: CGRect? = nil) throws
    -> (ScreenMap, Literal, Literal, String, Int)
  {
    let frame = try screen(app, mode, stage + "Before", expected: expected)
    let before = now
    // All pixels and recognized strings expire with the enclosing autorelease pool.
    let image = XCUIScreen.main.screenshot().image
    let shot = now
    cost?.shot = shot
    cost?.add(.screenshot, shot - before)
    guard shot - before <= 3000, let cg = image.cgImage else { throw Stop.capture }
    guard image.imageOrientation == .up else { throw Stop.imageOrientation }
    guard let map = timed(.mapping, "", {
      ScreenMap(frame, width: cg.width, height: cg.height, portrait: true)
    }) else { throw Stop.mapping }
    _ = try screen(app, mode, stage + "After", expected: frame)
    let (request, handler) = timed(.setup) {
      let request = VNRecognizeTextRequest()
      request.recognitionLevel = .accurate
      request.recognitionLanguages = ["en-US"]
      request.usesLanguageCorrection = false
      return (request, VNImageRequestHandler(cgImage: cg, orientation: .up, options: [:]))
    }
    do {
      try timed(.vision) { try handler.perform([request]) }
    } catch {
      throw Stop.vision
    }
    var cancel = Literal("Cancel")
    var save = Literal("Save")
    try timed(.reduce) {
      guard let observations = request.results, observations.count <= 256 else { throw Stop.vision }
      for observation in observations {
        guard let top = observation.topCandidates(1).first,
          let box = map.project(observation.boundingBox)
        else { throw Stop.mapping }
        cancel.receive(top.string, confidence: top.confidence, box: box)
        save.receive(top.string, confidence: top.confidence, box: box, anchor: writer)
      }
    }
    cost?.matches = "\(save.exact) \(save.related) \(save.aligned)"
    // OCR stays full-screen. Only omit the bitmap when no symbol result can be used.
    guard Mark.eligible(region, size: frame.size) else {
      cost?.hint = region == nil ? "noRegion" : "invalidRegion"
      return (map, cancel, save, "unlocated", shot)
    }
    let width = Int(frame.width)
    let height = Int(frame.height)
    let gray = try timed(.gray) { () throws -> CGContext in
      guard let context = CGContext(
        data: nil, width: width, height: height, bitsPerComponent: 8,
        bytesPerRow: width, space: CGColorSpaceCreateDeviceGray(),
        bitmapInfo: CGImageAlphaInfo.none.rawValue)
      else { throw Stop.capture }
      context.draw(cg, in: frame)
      return context
    }
    guard let ptr = gray.data?.assumingMemoryBound(to: UInt8.self) else { throw Stop.capture }
    let hint = timed(.symbol) {
      withExtendedLifetime(gray) {
        Mark.classify(region, size: frame.size) { x, y in Int(ptr[y * width + x]) }
      }
    }
    cost?.hint = hint
    return (map, cancel, save, hint, shot)
  }

  @MainActor
  private func reference(_ app: XCUIApplication, _ mode: String, _ initial: CGRect,
                         _ window: StartupWindow) throws -> (ScreenMap, Bool) {
    // The first reference lookup is a separate calibration operation. Stamp the
    // handoff after the complete launch loop, including its last activity write.
    let entered = try checkpoint(window, mode, "handoff")
    cost = CaptureCost(stage: "ref", start: entered)
    let first = app.staticTexts["referenceCancel"]
    let last = app.staticTexts["referenceSave"]
    let mark = app.images["referenceX"]
    let appeared = timed(.anchors, "lookup") { first.waitForExistence(timeout: 12) }
    event(mode, "handoff \(entered)")
    guard appeared, timed(.anchors, "exists", { last.exists && first.exists }) else {
      _ = try screen(app, mode, "refBefore", expected: initial)
      throw Stop.anchors
    }
    let a = timed(.anchors, "first") { first.frame }
    let b = timed(.anchors, "last") { last.frame }
    let r = timed(.anchors, "icon") { mark.exists ? mark.frame : nil }
    let (map, cancel, save, hint, shot) = try capture(app, mode, "ref", expected: initial, region: r)
    guard let c = cancel.box, let s = save.box, timed(.mapping, "", { map.calibrated(c, s, a, b) })
    else { throw Stop.reference }
    _ = try screen(app, mode, "refVerify", expected: map.screen)
    guard timed(.anchors, "verify", {
      first.exists && last.exists && first.frame == a && last.frame == b
        && mark.exists == (r != nil) && (r == nil || mark.frame == r)
    }) else { throw Stop.anchors }
    let checked = now
    guard checked - shot < 15_000 else { throw Stop.timing }
    finish(checked)
    return (map, hint == "diagonal")
  }

  @MainActor
  private func control(_ app: XCUIApplication, saving: Bool) -> Control {
    let names = (saving ? ["Save"] : ["Cancel", "Close", "Dismiss"]) as NSArray
    let predicate = NSPredicate(format: "label IN %@ OR identifier IN %@", names, names)
    let part: CaptureCost.Part = saving ? .save : .cancel
    let buttons = timed(part, "buttonQuery") { app.buttons.matching(predicate) }
    let wrappers = timed(part, "wrapperQuery") { app.otherElements.matching(predicate) }
    let b = timed(part, "buttons") { buttons.count }
    let w = timed(part, "wrappers") { wrappers.count }
    if b + w == 0 { return Control(state: "none", frame: nil) }
    guard b + w == 1 else { return Control(state: "many", frame: nil) }
    let element = timed(part, "first") { (b == 1 ? buttons : wrappers).firstMatch }
    guard timed(part, "exists", { element.exists }) else { return Control(state: "changed", frame: nil) }
    let label = timed(part, "label") { element.label }
    let id = timed(part, "id") { element.identifier }
    let key = label.isEmpty ? id : label
    let allowed = saving ? ["Save"] : ["Cancel", "Close", "Dismiss"]
    let opposite = saving ? ["Cancel", "Close", "Dismiss"] : ["Save"]
    guard allowed.contains(key), !opposite.contains(id) else {
      return Control(state: "conflict", frame: nil)
    }
    if !saving && (key != "Cancel" || id == "Close" || id == "Dismiss") {
      return Control(state: "alternate", frame: timed(part, "frame") { element.frame })
    }
    let kind = b == 1 ? "button" : "wrapper"
    let enabled = timed(part, "enabled") { element.isEnabled }
    let state = !enabled ? "Disabled" : (timed(part, "hit", { element.isHittable }) ? "Hit" : "Blocked")
    return Control(state: kind + state, frame: timed(part, "frame") { element.frame })
  }

  @MainActor
  private func field(_ app: XCUIApplication, _ name: String) -> Control {
    let fields = timed(.field, "query") { app.textFields }
    let count = timed(.field, "count") { fields.count }
    guard count == 1 else { return Control(state: count == 0 ? "none" : "many", frame: nil) }
    let item = timed(.field, "first") { fields.firstMatch }
    guard timed(.field, "exists", { item.exists }) else { return Control(state: "changed", frame: nil) }
    let value = timed(.field, "value") { item.value as? String }
    let matched = value == name || value == name + ".jpg"
    return Control(state: matched ? "bound" : "unbound", frame: timed(.field, "frame") { item.frame })
  }

  @MainActor
  private func sample(_ app: XCUIApplication, _ mode: String, map: ScreenMap, icon: Bool, name: String) throws
    -> (FrameReading, Int)
  {
    let exit = control(app, saving: false)
    let writer = control(app, saving: true)
    let filename = field(app, name)
    let (actual, cancel, save, hint, shot) = try capture(
      app, mode, "sample", expected: map.screen, region: icon ? exit.frame : nil, writer: writer.frame)
    let keyboard = timed(.blockers, "query") { app.keyboards.firstMatch }
    var blockers = [CGRect]()
    if timed(.blockers, "keyboard", { keyboard.exists }) {
      blockers.append(timed(.blockers, "frame") { keyboard.frame })
    }
    let open = app.buttons["open"]
    let discard = app.buttons["discard"]
    let occupied = timed(.blockers, "open", { open.exists && open.isHittable })
      || timed(.blockers, "discard", { discard.exists && discard.isHittable })
    guard map == actual, try screen(app, mode, "sampleVerify", expected: map.screen) == map.screen
    else { throw Stop.mapping }
    return timed(.mapping) {
      (FrameReading(
        cancel: cancel, save: save, exit: exit, writer: writer, field: filename,
        mark: icon ? hint : "uncalibrated", blockers: blockers, occupied: occupied,
        screen: map.screen), shot)
    }
  }

  @MainActor
  private func inspect(_ mode: String) throws {
    // Append bounded method activities only after measurement. No per-query XCTest logging.
    defer {
      let summary = "journal \(writes.count) \(writes.total) \(writes.peak)"
      for row in profiles { event(mode, row) }
      event(mode, summary)
    }
    do {
      try measure(mode)
    } catch let reason as Stop {
      finish(now, complete: false)
      event(mode, "stop " + reason.rawValue)
      throw reason
    }
  }

  @MainActor
  private func measure(_ mode: String) throws {
    continueAfterFailure = false
    let token = UUID().uuidString
    // The random test-only correlation key stays inside the ephemeral result bundle.
    XCTContext.runActivity(named: "MK14A[\(mode) open \(token)]") { _ in event(mode, "schema") }
    let app = XCUIApplication()
    app.launchArguments = ["-AppleLanguages", "(en)", "-AppleLocale", "en_US"]
    app.launchEnvironment = ["LAB_MODE": mode, "LAB_ID_1": token]
    // One fixture request before launch. Only the post-launch polls measure device direction.
    event(mode, "portrait request \(now)")
    XCUIDevice.shared.orientation = .portrait
    event(mode, "portrait returned \(now)")
    app.launch()
    let window = StartupWindow(origin: now)
    let initial = try screen(app, mode, "launch", window: window)
    let (map, icon) = try autoreleasepool { try reference(app, mode, initial, window) }
    event(mode, "calibrated \(icon ? 1 : 0)")
    cost = CaptureCost(stage: "baseline", start: now)
    let proceed = app.buttons["referenceDone"]
    guard timed(.anchors, "proceed", { proceed.exists && proceed.isEnabled && proceed.isHittable })
    else { throw Stop.reference }
    timed(.anchors, "continue") { proceed.tap() }
    let presenter = app.buttons["open"]
    guard timed(.anchors, "baseline", {
      presenter.waitForExistence(timeout: 8) && presenter.isEnabled && presenter.isHittable
        && !app.staticTexts["referenceCancel"].exists && !app.staticTexts["referenceSave"].exists
        && !app.images["referenceX"].exists && app.textFields.count == 0
    }),
      try screen(app, mode, "baselineReady", expected: map.screen) == map.screen
    else { throw Stop.scope }
    // Negative visual control after removing the reference panel.
    let blank = try autoreleasepool {
      try capture(app, mode, "baseline", expected: map.screen, region: nil)
    }
    guard blank.0 == map, blank.1.state == "none", timed(.anchors, "ready", { presenter.isHittable }) else {
      throw Stop.reference
    }
    finish(now)
    event(mode, "baseline")
    let start = now
    cost = CaptureCost(stage: "survey", start: start)
    event(mode, "present \(start)")
    timed(.anchors, "open") { presenter.tap() }
    // Wait for a useful observation, without making Save or a filename field mandatory.
    _ = timed(.anchors, "wait") { app.buttons["Save"].waitForExistence(timeout: 12) }
    // Preserve an independent text-only observation before live control queries.
    // It never counts toward the two corroborated samples.
    let pilot = try autoreleasepool {
      try capture(app, mode, "survey", expected: map.screen, region: nil)
    }
    guard pilot.0 == map else { throw Stop.mapping }
    finish(now)
    event(mode, "survey \(pilot.4) \(pilot.1.state) \(pilot.2.state)")
    var previous: FrameReading?
    var count = 0
    while now - start < 60_000 && count < 8 {
      let begin = now
      cost = CaptureCost(stage: "sample\(count + 1)", start: begin)
      let (current, shot) = try autoreleasepool {
        try sample(app, mode, map: map, icon: icon, name: "MediaKit-" + token)
      }
      let end = now
      finish(end)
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
    guard count >= 2, try screen(app, mode, "finish", expected: map.screen) == map.screen
    else { throw Stop.scope }
    event(mode, "end \(count)")
    // The picker stays open. No hit, dismissal, retention or accessibility credit.
  }
}
