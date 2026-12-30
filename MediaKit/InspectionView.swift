import MediaKitCore
import SwiftUI
import UniformTypeIdentifiers

#if DEBUG && targetEnvironment(simulator)
  import Combine
  import UIKit
#endif

struct InspectionView: View {
  @Environment(\.scenePhase) private var scenePhase
  @State private var choosing = false
  @State private var model = InspectionModel(inspect: ImageInspector.inspect)

  var body: some View {
    NavigationStack {
      ScrollView {
        VStack(alignment: .leading, spacing: 24) {
          Label("HEIC to JPEG", systemImage: "photo")
            .font(.title2.bold())
            .accessibilityAddTraits(.isHeader)
          Text("Convert on this device. The original stays unchanged.")
            .foregroundStyle(.secondary)
          Button {
            choosing = true
            #if DEBUG && targetEnvironment(simulator)
              PickerObservation.record("request")
            #endif
          } label: {
            Label("Choose image", systemImage: "folder")
              .frame(maxWidth: .infinity, minHeight: 44)
          }
          .buttonStyle(.borderedProminent)
          .controlSize(.large)
          .disabled(model.busy)
          .accessibilityIdentifier("chooseImage")

          switch model.state {
          case .empty:
            Label(
              "Choose one 8-bit SDR still without transparency, up to 32 MiB.",
              systemImage: "info.circle"
            )
            .foregroundStyle(.secondary)
          case .reading:
            ProgressView("Inspecting image…")
          case .preview(let inspection):
            preview(inspection)
          case .cancelled(let inspection):
            Text("Conversion cancelled. No JPEG was saved.")
            preview(inspection)
          case .failed(let inspection, let error):
            Text(error.explanation)
              .accessibilityIdentifier("conversionError")
            preview(inspection)
          case .converting:
            ProgressView(model.cancelling ? "Cancelling…" : "Converting and verifying JPEG…")
              .accessibilityIdentifier("conversionProgress")
            Button("Cancel conversion") { model.cancel() }
              .buttonStyle(.bordered)
              .controlSize(.large)
              .disabled(model.cancelling)
              .accessibilityIdentifier("cancelConversion")
          case .ready(let output):
            JPEGExportView(output: output, finish: model.clear)
          case .rejected(let error):
            GroupBox {
              Text(error.explanation)
                .frame(maxWidth: .infinity, alignment: .leading)
                .padding(.top, 4)
                .accessibilityIdentifier("reason")
            } label: {
              Label("Plan unavailable", systemImage: "exclamationmark.triangle")
                .accessibilityElement(children: .combine)
                .accessibilityLabel("Plan unavailable")
                .accessibilityIdentifier("rejected")
                .accessibilityAddTraits(.isHeader)
            }
          }
        }
        .frame(maxWidth: 560, alignment: .leading)
        .padding(20)
        .frame(maxWidth: .infinity)
      }
      .navigationTitle("MediaKit")
      .onChange(of: scenePhase) { _, phase in
        #if DEBUG && targetEnvironment(simulator)
          PickerObservation.record(
            phase == .active ? "active" : phase == .background ? "background" : "inactive")
        #endif
        if phase == .background { model.cancel() }
      }
      .fileImporter(
        isPresented: $choosing, allowedContentTypes: [.image], allowsMultipleSelection: false
      ) {
        selection in
        #if DEBUG && targetEnvironment(simulator)
          Task { @MainActor in PickerObservation.record("importResult") }
        #endif
        Task { await model.select(selection) }
      }
      #if DEBUG && targetEnvironment(simulator)
        .onChange(of: choosing) { _, value in PickerObservation.binding(value) }
        .onReceive(
          NotificationCenter.default.publisher(
            for: UIApplication.didReceiveMemoryWarningNotification)
        ) { _ in
          PickerObservation.record("memory")
        }
        .task {
          PickerObservation.record("launch")
          // UI tests supply only a tiny synthetic image. Exercise the real inspector and planner.
          guard let fixture = ProcessInfo.processInfo.environment["MEDIAKIT_TEST_IMAGE"],
            fixture.utf8.count < 4096, let data = Data(base64Encoded: fixture)
          else { return }
          model.inspectFixture(data)
          PickerObservation.record("inspected")
        }
      #endif
    }
  }

  @ViewBuilder private func preview(_ inspection: Inspection) -> some View {
    let plan = inspection.plan
    Text("No image is converted or saved in this preview.")
      .foregroundStyle(.secondary)
      .accessibilityIdentifier("readOnly")
    Button("Convert to JPEG") {
      Task { await model.convert(using: JPEGConverter.convert) }
    }
    .disabled(model.busy)
    .controlSize(.large)
    .buttonStyle(.borderedProminent)
    .accessibilityIdentifier("convertJPEG")
    GroupBox {
      VStack(alignment: .leading, spacing: 10) {
        Text(pixels(plan.output.dimensions))
          .font(.title2.monospacedDigit().bold())
          .accessibilityIdentifier("outputDimensions")
        Text(
          "Upright · \(plan.output.bitsPerComponent)-bit sRGB · \(plan.output.quality.formatted(.percent)) quality"
        )
        Text("Source metadata would be omitted.")
          .foregroundStyle(.secondary)
      }
      .frame(maxWidth: .infinity, alignment: .leading)
      .padding(.top, 8)
    } label: {
      Label("JPEG plan preview", systemImage: "rectangle.dashed")
        .accessibilityElement(children: .combine)
        .accessibilityLabel("JPEG plan preview")
        .accessibilityAddTraits(.isHeader)
        .accessibilityIdentifier("preview")
    }

    VStack(alignment: .leading, spacing: 10) {
      Text("Source details")
        .font(.headline)
        .accessibilityAddTraits(.isHeader)
      Text("One HEIC still · no alpha channel")
      Text("Stored size \(pixels(inspection.source.dimensions))")
      Text(
        "Orientation \(plan.orientationToApply.displayName) (EXIF \(plan.orientationToApply.rawValue))"
      )
      Text(plan.sourceColorSpace == .displayP3 ? "8-bit SDR · Display P3" : "8-bit SDR · sRGB")
    }
  }

  private func pixels(_ size: PixelDimensions) -> String {
    "\(size.width) × \(size.height) pixels"
  }
}

#if DEBUG && targetEnvironment(simulator)
  // Opt-in, disposable simulator probes. No source URLs, destination paths,
  // controller descriptions, errors or accessibility text. No view mutations.
  @MainActor
  enum PickerObservation {
    private static let file: URL? = {
      guard let flow = ProcessInfo.processInfo.environment["MEDIAKIT_UI_PROBE"],
        ["import", "cancel", "save", "preview", "rejected"].contains(flow)
      else { return nil }
      if flow == "cancel" && sharedOrigin == nil { return nil }
      return FileManager.default.temporaryDirectory.appendingPathComponent("MKProbe-\(flow)")
    }()
    // Use the same simulator uptime origin as the UI test for cancellation.
    // Report only elapsed intervals, never system uptime.
    private static let sharedOrigin: TimeInterval? = {
      let now = ProcessInfo.processInfo.systemUptime
      if let raw = ProcessInfo.processInfo.environment["MEDIAKIT_PROBE_ORIGIN"],
        let origin = TimeInterval(raw), origin > 0, origin <= now, now - origin < 300
      {
        return origin
      }
      return nil
    }()
    private static let start = sharedOrigin ?? ProcessInfo.processInfo.systemUptime
    private static var rows = [String]()
    private static var last = ""
    private static var generation = 0
    private static var tokens = [String]()

    // Bind only synthetic, app-generated UUIDs to their requests on this
    // disposable simulator. The host compares them privately and emits counts.
    static func exportToken(_ suggestion: String?) {
      guard let file, tokens.count < 2,
        ProcessInfo.processInfo.environment["MEDIAKIT_TEST_IMAGE"] != nil,
        let suggestion, suggestion.hasPrefix("MediaKit-"),
        let id = UUID(uuidString: String(suggestion.dropFirst("MediaKit-".count)))
      else { return }
      tokens.append(id.uuidString)
      try? Data(tokens.joined(separator: "\n").utf8).write(
        to: file.appendingPathExtension("tokens"), options: .atomic)
    }

    static func binding(_ value: Bool) {
      guard file != nil else { return }
      generation += 1
      let id = generation
      record(value ? "bound" : "cleared")
      // Observe transitions without delaying a tap or driving the picker.
      Task { @MainActor in
        let comparing = ProcessInfo.processInfo.environment["MEDIAKIT_UI_PROBE"] == "cancel"
        let samples = comparing ? (value ? 252 : 24) : (value ? 56 : 8)
        for index in 0..<samples {
          try? await Task.sleep(for: .milliseconds(index < 8 ? 125 : 500))
          guard generation == id, !Task.isCancelled else { return }
          record("sample")
        }
      }
    }

    // Opt-in only for the disposable cancellation test. A missing or stale
    // pulse must never authorize an interaction. No UI or delegate mutation.
    private static weak var witnessedPicker: UIDocumentPickerViewController?
    private static var witnessed = false

    private static func sheetPulse(
      _ file: URL, _ controller: UIViewController?, _ elapsed: Int, _ settled: Bool
    ) {
      guard ProcessInfo.processInfo.environment["MEDIAKIT_SHEET_PROBE"] == "1",
        sharedOrigin != nil, tokens.count == 1
      else { return }
      let url = file.appendingPathExtension("sheet")
      var pulse = "blocked"
      defer { try? Data(pulse.utf8).write(to: url, options: .atomic) }
      guard generation == 1, settled, let host = controller,
        let sheet = host.presentationController as? UISheetPresentationController,
        sheet.presentedViewController === host, !host.isModalInPresentation,
        host.transitionCoordinator == nil, host.presentedViewController == nil,
        let view = host.viewIfLoaded, !view.isHidden, let window = view.window, window.isKeyWindow,
        let scene = window.windowScene, scene.activationState == .foregroundActive,
        scene.interfaceOrientation == .portrait, sheet.containerView?.window === window
      else { return }
      let pickers = ([host] + host.children).compactMap { $0 as? UIDocumentPickerViewController }
      guard pickers.count == 1, let picker = pickers.first,
        !witnessed || witnessedPicker === picker, !picker.isModalInPresentation,
        !picker.isBeingPresented, !picker.isBeingDismissed, picker.presentedViewController == nil,
        let content = picker.viewIfLoaded, !content.isHidden, content.window === window
      else { return }
      witnessedPicker = picker
      witnessed = true
      let space = scene.screen.coordinateSpace
      let screen = space.bounds
      let frame = content.convert(content.bounds, to: space)
      guard screen.origin == .zero, screen.width < screen.height,
        window.convert(window.bounds, to: space) == screen,
        screen.contains(frame), !frame.isEmpty
      else { return }
      let points = [screen.width, screen.height, frame.minX, frame.minY, frame.width, frame.height]
      pulse = "\(elapsed) \(tokens[0]) " + points.map { String(Double($0)) }.joined(separator: " ")
    }


    static func record(_ event: String) {
      guard let file, rows.count < 64 else { return }
      let app = UIApplication.shared
      let active = app.applicationState == .active
      let windows = app.connectedScenes.compactMap { $0 as? UIWindowScene }.flatMap { $0.windows }
      let root = windows.first(where: { $0.isKeyWindow })?.rootViewController
      var controller = root?.presentedViewController
      while let next = controller?.presentedViewController { controller = next }
      let kind: String
      if let controller {
        if controller is UIDocumentPickerViewController
          || controller.children.contains(where: { $0 is UIDocumentPickerViewController })
        {
          kind = "picker"
        } else {
          kind = controller is UIAlertController ? "alert" : "other"
        }
      } else {
        kind = root == nil ? "noRoot" : "none"
      }
      let attached = controller?.viewIfLoaded?.window != nil
      let moving = controller?.isBeingPresented == true || controller?.isBeingDismissed == true
      // These hints cannot establish that interactive dismissal is allowed.
      let sheet = controller?.presentationController is UISheetPresentationController
      let locked = controller?.isModalInPresentation == true
      let elapsed = max(0, Int((ProcessInfo.processInfo.systemUptime - start) * 1000))
      sheetPulse(file, controller, elapsed, active && attached && !moving && sheet && !locked)
      let state =
        "active=\(active ? 1 : 0) controller=\(kind) attached=\(attached ? 1 : 0) moving=\(moving ? 1 : 0)"
        + " sheet=\(sheet ? 1 : 0) locked=\(locked ? 1 : 0)"
      if event == "sample" && state == last { return }
      last = state
      rows.append("ms=\(elapsed) event=\(event) \(state)")
      try? Data(rows.joined(separator: "\n").utf8).write(to: file, options: .atomic)
    }
  }
#endif
