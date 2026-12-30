import Dispatch
import Foundation

// Geometry is used only for comparing observations. This module produces no action point.
struct ScreenMap: Equatable {
  let screen: CGRect
  let width: Int
  let height: Int

  static func validScreen(_ screen: CGRect) -> Bool {
    screen.origin == .zero && screen.size.width >= 300 && screen.size.height > screen.size.width
      && screen.size.height <= 1500
  }

  init?(_ screen: CGRect, width: Int, height: Int, portrait: Bool) {
    guard portrait, Self.validScreen(screen), (300...3000).contains(width), (width...5000).contains(height),
      width * height <= 8_000_000
    else { return nil }
    let sx = CGFloat(width) / screen.width
    let sy = CGFloat(height) / screen.height
    guard (1...4).contains(sx), abs(sx - sy) < 0.002, abs(sx - sx.rounded()) < 0.002
    else { return nil }
    self.screen = screen
    self.width = width
    self.height = height
  }

  func project(_ normalized: CGRect) -> CGRect? {
    guard normalized.size.width > 0, normalized.size.height > 0,
      CGRect(x: 0, y: 0, width: 1, height: 1).contains(normalized)
    else { return nil }
    // Vision uses the lower left. UIKit and element frames use the upper left.
    let box = CGRect(
      x: normalized.minX * screen.width, y: (1 - normalized.maxY) * screen.height,
      width: normalized.width * screen.width, height: normalized.height * screen.height)
    return screen.contains(box) ? box : nil
  }

  func calibrated(_ cancel: CGRect, _ save: CGRect, _ first: CGRect, _ last: CGRect) -> Bool {
    guard [cancel, save, first, last].allSatisfy({ screen.contains($0) && !$0.isEmpty }),
      first.midX + screen.width * 0.25 < last.midX,
      first.midY + screen.height * 0.35 < last.midY
    else { return false }
    func centered(_ word: CGRect, _ label: CGRect) -> Bool {
      let dx: CGFloat = abs(word.midX - label.midX)
      let dy: CGFloat = abs(word.midY - label.midY)
      let widthRatio: CGFloat = word.width / label.width
      let heightRatio: CGFloat = word.height / label.height
      return dx <= 9 && dy <= 9 && (0.5...1.4).contains(widthRatio)
        && (0.35...1.4).contains(heightRatio)
    }
    return centered(cancel, first) && centered(save, last)
  }
}

// Reduce text immediately. No unrecognized text or OCR alternatives enter a receipt.
struct Literal {
  let key: String
  private(set) var state = "none"
  private(set) var box: CGRect?
  private(set) var exact = 0
  private(set) var related = 0
  private(set) var aligned = 0

  init(_ key: String) { self.key = key }

  mutating func receive(_ text: String, confidence: Float, box: CGRect, anchor: CGRect? = nil) {
    let value = text.trimmingCharacters(in: .whitespacesAndNewlines)
    guard value.lowercased().contains(key.lowercased()) else { return }
    // Count every candidate, even after a collision. Never use these counts to resolve one.
    let strong = value == key && (0.8...1).contains(confidence)
    if strong {
      exact += 1
      if anchor?.insetBy(dx: -3, dy: -3).contains(box) == true { aligned += 1 }
    } else {
      related += 1
    }
    if state != "none" {
      state = "multiple"
      self.box = nil
    } else if strong {
      state = "literal"
      self.box = box
    } else {
      state = "uncertain"
    }
  }
}

struct Control {
  let state: String
  let frame: CGRect?

  func relation(to text: Literal) -> String {
    guard let frame, let box = text.box else { return "unpaired" }
    return frame.insetBy(dx: -3, dy: -3).contains(box) ? "aligned" : "disjoint"
  }
}

// A symmetric, high-contrast diagonal pattern is an icon hint only. It has no semantic meaning.
// Restrict analysis to a measured rectangle and compare diagonals with axial neighbors.
enum Mark {
  static func eligible(_ rect: CGRect?, size: CGSize) -> Bool {
    guard let r = rect, !r.isEmpty, CGRect(origin: .zero, size: size).contains(r) else { return false }
    return (20...88).contains(r.width) && (20...88).contains(r.height)
  }

  static func classify(_ rect: CGRect?, size: CGSize, luma: (Int, Int) -> Int) -> String {
    guard let r = rect, eligible(r, size: size) else { return "unlocated" }
    let x = Int(r.midX)
    let y = Int(r.midY)
    var lo = 255
    var hi = 0
    var positive = 0
    var negative = 0
    for d in 3...min(9, Int(min(r.width, r.height) * 0.35)) {
      let arms = [
        luma(x, y), luma(x - d, y - d), luma(x + d, y - d), luma(x - d, y + d), luma(x + d, y + d),
      ]
      let sides = [luma(x - d, y), luma(x + d, y), luma(x, y - d), luma(x, y + d)]
      lo = min(lo, (arms + sides).min() ?? 255)
      hi = max(hi, (arms + sides).max() ?? 0)
      if (arms.min() ?? 0) - (sides.max() ?? 255) > 42 { positive += 1 }
      if (sides.min() ?? 0) - (arms.max() ?? 255) > 42 { negative += 1 }
    }
    if max(positive, negative) >= 2 { return "diagonal" }
    return hi - lo < 20 ? "lowContrast" : "other"
  }
}

struct FrameReading {
  let cancel: Literal
  let save: Literal
  let exit: Control
  let writer: Control
  let field: Control
  let mark: String
  let blockers: [CGRect]
  let occupied: Bool
  let screen: CGRect

  var regions: [CGRect?] { [cancel.box, save.box, exit.frame, writer.frame, field.frame] }
  var risk: String {
    if occupied { return "busy" }
    let boxes = regions.compactMap { $0 }
    if boxes.contains(where: { $0.isEmpty || !screen.contains($0) }) { return "clipped" }
    for a in [cancel.box, exit.frame].compactMap({ $0 }) {
      for b in [save.box, writer.frame].compactMap({ $0 }) where a.intersects(b) {
        return "overlap"
      }
    }
    for box in [cancel.box, save.box, exit.frame, writer.frame].compactMap({ $0 }) {
      if (blockers + [field.frame].compactMap { $0 }).contains(where: { $0.intersects(box) }) {
        return "obstruction"
      }
    }
    return "clear"
  }

  var record: String {
    [
      cancel.state, save.state, exit.state, writer.state, field.state,
      exit.relation(to: cancel), writer.relation(to: save), mark, risk,
    ].joined(separator: " ")
  }

  func agrees(with previous: FrameReading?) -> Bool {
    guard let previous, record == previous.record, screen == previous.screen else { return false }
    for (old, new) in zip(previous.regions, regions) {
      switch (old, new) {
      case (nil, nil): continue
      case (.some(let a), .some(let b)):
        guard abs(a.minX - b.minX) <= 3, abs(a.minY - b.minY) <= 3,
          abs(a.maxX - b.maxX) <= 3, abs(a.maxY - b.maxY) <= 3
        else { return false }
      default: return false
      }
    }
    return true
  }
}

// Only the launch phase may wait. A subsequent scope change invalidates this observation.
struct ScopeReading {
  enum App: String { case foreground, pending, stopped, changed }
  enum Direction: String { case portrait, unknown, inverted, landscape, flat, other }
  enum Decision: String { case wait, ready, reject, deadline, limit }

  let app: App
  let alert: Bool?
  let direction: Direction
  let geometry: String

  init(app: App, alert: Bool?, direction: Direction, frame: CGRect, expected: CGRect?) {
    self.app = app
    self.alert = alert
    self.direction = direction
    if app != .foreground {
      geometry = "unavailable"
    } else if !ScreenMap.validScreen(frame) {
      geometry = "invalid"
    } else {
      geometry = expected == nil || frame == expected ? "valid" : "changed"
    }
  }

  var record: String {
    let alerts = alert.map { $0 ? "alert" : "clear" } ?? "unchecked"
    return [app.rawValue, alerts, direction.rawValue, geometry].joined(separator: " ")
  }

  var clear: Bool {
    app == .foreground && alert == false && direction == .portrait && geometry == "valid"
  }

  func decide(launch: Bool, index: Int, elapsed: Int, previousClear: Bool) -> Decision {
    guard elapsed >= 0, alert == false, app != .stopped,
      direction == .portrait || direction == .unknown,
      geometry == "valid" || geometry == "unavailable"
    else { return .reject }
    if !launch { return clear ? .ready : .reject }
    if elapsed >= 8_000 { return .deadline }
    if clear && previousClear { return .ready }
    return index < 10 ? .wait : .limit
  }
}

// Only this latch crosses queues. All decisions, including the handoff receipt,
// sample the same uptime as the launch origin while holding the lock.
final class StartupWindow: @unchecked Sendable {
  static let milliseconds = 8_000
  private static var uptime: Int { Int(ProcessInfo.processInfo.systemUptime * 1000) }
  let origin: Int
  private let lock = NSLock()
  private var closed = false
  private var last: Int

  init(origin: Int) {
    self.origin = origin
    last = origin
    // Scheduling the monitor must not start a second eight-second window.
    let remaining = max(0, Self.milliseconds - max(0, Self.uptime - origin))
    DispatchQueue.global(qos: .userInitiated).asyncAfter(deadline: .now() + .milliseconds(remaining)) { [weak self] in
      self?.expire()
    }
  }

  private func expire() {
    lock.lock()
    defer { lock.unlock() }
    if Self.uptime - origin >= Self.milliseconds { closed = true }
  }

  // A synchronous XCTest call can finish late. Never rely on the monitor firing
  // before the next decision, or on a timestamp supplied before acquiring the lock.
  func admit(finish: Bool) -> (stamp: Int, accepted: Bool) {
    lock.lock()
    defer { lock.unlock() }
    let stamp = Self.uptime
    let accepted = !closed && stamp >= last && stamp - origin < Self.milliseconds
    if !accepted || finish { closed = true }
    last = stamp
    return (stamp, accepted)
  }
}

// Bounded, main-thread diagnostic totals. No pixels, coordinates, strings from the UI or actions.
struct CaptureCost {
  enum Part: Int, CaseIterable {
    case anchors, scope, screenshot, mapping, setup, vision, reduce, gray, symbol
    case cancel, save, field, blockers
  }

  let stage: String
  let start: Int
  var shot = 0
  var matches = "0 0 0"
  var activities = 0
  var hint = "skipped"
  private(set) var totals = Array(repeating: 0, count: Part.allCases.count)
  private(set) var calls = 0
  private(set) var peak = "none"
  private(set) var longest = 0

  mutating func add(_ part: Part, _ ms: Int, query: String = "") {
    totals[part.rawValue] += ms
    if !query.isEmpty {
      if calls == 0 || ms > longest {
        peak = "\(part).\(query)"
        longest = ms
      }
      calls += 1
    }
  }

  func record(end: Int, complete: Bool) -> String {
    let values = totals.map(String.init).joined(separator: " ")
    return "cost \(stage) \(complete ? 1 : 0) \(start) \(shot) \(end) \(values) "
      + "\(calls) \(peak) \(longest) \(matches) \(hint) \(activities)"
  }
}
