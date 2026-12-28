import SwiftUI
import UIKit
import UniformTypeIdentifiers

#if !DEBUG || !targetEnvironment(simulator)
  #error("Synthetic simulator experiment only")
#endif

private struct Sample: FileDocument {
  static var readableContentTypes: [UTType] { [.jpeg] }
  let bytes: Data

  init(_ bytes: Data) { self.bytes = bytes }
  init(configuration: ReadConfiguration) throws { throw CocoaError(.fileReadUnsupportedScheme) }

  func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
    FileWrapper(regularFileWithContents: bytes)
  }
}

@MainActor
private final class Observation: NSObject, ObservableObject, UIDocumentPickerDelegate {
  private let environment = ProcessInfo.processInfo.environment
  var mode: String { environment["LAB_MODE"] ?? "" }
  var swiftUI: Bool { mode.hasPrefix("swift") }
  @Published private(set) var jpeg = Data(base64Encoded: sampleBase64)
  @Published private(set) var busy = false
  @Published private(set) var status = "ready"
  private(set) var name = ""
  private var index = 0
  private var events = [String]()
  private var inputs = [URL]()
  private var expected: UIDocumentPickerViewController?
  private var failed = false
  private let temp = FileManager.default.temporaryDirectory

  private var root: UIViewController? {
    let scenes = UIApplication.shared.connectedScenes.compactMap { $0 as? UIWindowScene }
      .filter { $0.activationState == .foregroundActive }
    guard scenes.count == 1 else { return nil }
    return scenes[0].keyWindow?.rootViewController
  }

  // Only fixed words, uptime and synthetic IDs in a disposable simulator container.
  func record(_ key: String) {
    guard !failed else { return }
    let ms = Int(ProcessInfo.processInfo.systemUptime * 1000)
    let value = key == "request" ? " " + name : ""
    events.append("\(mode) \(index) \(ms) \(key)\(value)")
    do {
      try Data(events.joined(separator: "\n").utf8).write(
        to: temp.appendingPathComponent("LabTrace"), options: .atomic)
    } catch {
      failed = true
      status = "failed"
    }
    if key == "invalid" {
      failed = true
      status = "failed"
    }
  }

  func request() -> Bool {
    guard !busy, !failed, let jpeg, index < 2, let parent = root,
      parent.presentedViewController == nil, parent.viewIfLoaded?.window != nil,
      let raw = environment["LAB_ID_\(index + 1)"], let id = UUID(uuidString: raw)
    else {
      record("invalid")
      return false
    }
    index += 1
    name = "MediaKit-" + id.uuidString
    busy = true
    status = "pending"
    record("request")
    if !swiftUI {
      let url = temp.appendingPathComponent(name + ".jpg")
      do {
        try jpeg.write(to: url, options: .withoutOverwriting)
        inputs.append(url)
      } catch {
        record("invalid")
        return false
      }
      let controller = UIDocumentPickerViewController(forExporting: [url], asCopy: true)
      controller.delegate = self
      expected = controller
      parent.present(controller, animated: true)
    }
    Task { await observe() }
    return swiftUI
  }

  private func intact() -> Bool {
    guard let jpeg, jpeg.base64EncodedString() == sampleBase64 else { return false }
    return inputs.allSatisfy { (try? Data(contentsOf: $0)) == jpeg }
  }

  // Observation only. Never drive the presented controller or invoke its delegate.
  private func observe() async {
    let deadline = ProcessInfo.processInfo.systemUptime + 105
    var seen: UIDocumentPickerViewController?
    while !failed && ProcessInfo.processInfo.systemUptime < deadline {
      if let parent = root {
        if let front = parent.presentedViewController {
          let candidates = ([front] + front.children).compactMap {
            $0 as? UIDocumentPickerViewController
          }
          if candidates.count == 1, let picker = candidates.first,
            picker.viewIfLoaded?.window != nil, !front.isBeingPresented, !front.isBeingDismissed,
            front.transitionCoordinator == nil, front.presentedViewController == nil
          {
            guard swiftUI || picker === expected, seen == nil || picker === seen
            else {
              record("invalid")
              return
            }
            if seen == nil {
              seen = picker
              record("settled")
            }
          }
        } else if let seen, seen.viewIfLoaded?.window == nil, parent.viewIfLoaded?.window != nil {
          guard intact() else {
            record("invalid")
            return
          }
          record("gone")
          busy = false
          return
        }
      }
      try? await Task.sleep(for: .milliseconds(150))
    }
    record("invalid")
  }

  func documentPickerWasCancelled(_ controller: UIDocumentPickerViewController) {
    guard !swiftUI, controller === expected else {
      record("invalid")
      return
    }
    record("delegateCancel")
    status = "cancelled"
  }

  func documentPicker(_ controller: UIDocumentPickerViewController, didPickDocumentsAt urls: [URL])
  {
    guard !swiftUI, controller === expected, urls.count == 1, urls.first?.isFileURL == true
    else {
      record("invalid")
      return
    }
    record("delegateSave")
    status = "saved"
  }

  func binding(_ value: Bool) {
    record(value ? "bound" : "clear")
    if !value && status == "pending" { status = "unconfirmed" }
  }

  func completion(_ result: Result<URL, Error>) {
    guard swiftUI else {
      record("invalid")
      return
    }
    switch result {
    case .success(let url) where url.isFileURL:
      record("completionSave")
      status = "saved"
    case .failure(let error) where (error as? CocoaError)?.code == .userCancelled:
      record("completionCancel")
      status = "cancelled"
    default: record("invalid")
    }
  }

  func discard() {
    guard !busy, intact() else {
      record("invalid")
      return
    }
    do {
      for url in inputs { try FileManager.default.removeItem(at: url) }
    } catch {
      record("invalid")
      return
    }
    jpeg = nil
    record("discard")
  }
}

@main
struct PickerLab: App {
  @StateObject private var model = Observation()
  @State private var exporting = false

  var body: some Scene {
    WindowGroup {
      if let jpeg = model.jpeg {
        VStack {
          Text(model.status).accessibilityIdentifier("outcome")
          Text(String(jpeg.count)).accessibilityIdentifier("size")
          Button("Save JPEG") {
            if model.request() { exporting = true }
          }.accessibilityIdentifier("open")
          Button("Discard", action: model.discard).accessibilityIdentifier("discard")
        }
        .disabled(model.busy || exporting)
        .onChange(of: exporting) { _, value in model.binding(value) }
        .fileExporter(
          isPresented: $exporting, document: Sample(jpeg), contentType: .jpeg,
          defaultFilename: model.name + ".jpg"
        ) { result in model.completion(result) }
      } else {
        Text("Discarded").accessibilityIdentifier("empty")
      }
    }
  }
}
