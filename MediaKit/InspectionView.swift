import MediaKitCore
import SwiftUI
import UniformTypeIdentifiers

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
        if phase == .background { model.cancel() }
      }
      .fileImporter(
        isPresented: $choosing, allowedContentTypes: [.image], allowsMultipleSelection: false
      ) {
        selection in
        Task { await model.select(selection) }
      }
      #if DEBUG && targetEnvironment(simulator)
        .task {
          // UI tests supply only a tiny synthetic image. Exercise the real inspector and planner.
          guard let fixture = ProcessInfo.processInfo.environment["MEDIAKIT_TEST_IMAGE"],
            fixture.utf8.count < 4096, let data = Data(base64Encoded: fixture)
          else { return }
          model.inspectFixture(data)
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
