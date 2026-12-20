import MediaKitCore
import SwiftUI
import UniformTypeIdentifiers

struct InspectionView: View {
  @State private var choosing = false
  @State private var model = InspectionModel(inspect: ImageInspector.inspect)

  var body: some View {
    NavigationStack {
      ScrollView {
        VStack(alignment: .leading, spacing: 24) {
          Label("Image inspector", systemImage: "photo")
            .font(.title2.bold())
            .accessibilityAddTraits(.isHeader)
          Text("Check a local HEIC image and preview a JPEG plan. No image is converted or saved.")
            .foregroundStyle(.secondary)
            .accessibilityIdentifier("readOnly")
          Button {
            choosing = true
          } label: {
            Label("Choose image", systemImage: "folder")
              .frame(maxWidth: .infinity, minHeight: 44)
          }
          .buttonStyle(.borderedProminent)
          .controlSize(.large)
          .disabled(model.state == .reading)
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
