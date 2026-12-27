import SwiftUI
import UniformTypeIdentifiers

/// The system exporter chooses the destination. No source URL reaches this boundary.
struct JPEGDocument: FileDocument {
  static var readableContentTypes: [UTType] { [.jpeg] }
  let output: JPEGOutput

  init(_ output: JPEGOutput) {
    self.output = output
  }

  init(configuration: ReadConfiguration) throws {
    throw CocoaError(.fileReadUnsupportedScheme)
  }

  func fileWrapper(configuration: WriteConfiguration) throws -> FileWrapper {
    wrapper()
  }

  func wrapper() -> FileWrapper {
    FileWrapper(regularFileWithContents: output.bytes)
  }
}

struct JPEGExportView: View {
  let output: JPEGOutput
  let finish: () -> Void
  @State private var exporting = false
  @State private var suggestedName: String?
  @State private var message = "Choose a new location in Files to keep this JPEG."

  var body: some View {
    VStack(alignment: .leading, spacing: 14) {
      Label("JPEG ready", systemImage: "checkmark.circle")
        .font(.title2.bold())
        .accessibilityElement(children: .combine)
        .accessibilityLabel("JPEG ready")
        .accessibilityAddTraits(.isHeader)
        .accessibilityIdentifier("ready")
      Text("Conversion complete. The original is unchanged.")
      let size = output.dimensions
      Text("\(String(size.width)) × \(String(size.height)) pixels")
        .accessibilityIdentifier("jpegDimensions")
      Text(ByteCountFormatter.string(fromByteCount: Int64(output.bytes.count), countStyle: .file))
        .accessibilityIdentifier("jpegSize")
      Text(message)
        .foregroundStyle(.secondary)
        .accessibilityIdentifier("saveStatus")
      Button("Save JPEG") {
        // A second save of the same result must not suggest replacing the first.
        suggestedName = suggestedName == nil ? output.name : JPEGOutput.newName()
        message = "Choose a new location in Files to keep this JPEG."
        exporting = true
        #if DEBUG && targetEnvironment(simulator)
          PickerObservation.exportToken(suggestedName)
          PickerObservation.record("request")
        #endif
      }
      .buttonStyle(.borderedProminent)
      .controlSize(.large)
      .accessibilityIdentifier("saveJPEG")
      Button("Discard in-memory copy", action: finish)
        .frame(minHeight: 44)
        .accessibilityIdentifier("discardJPEG")
    }
    .disabled(exporting)
    #if DEBUG && targetEnvironment(simulator)
      .onChange(of: exporting) { _, value in PickerObservation.binding(value) }
    #endif
    .fileExporter(
      isPresented: $exporting, document: JPEGDocument(output),
      contentType: .jpeg, defaultFilename: (suggestedName ?? output.name) + ".jpg"
    ) { result in
      switch result {
      case .success:
        #if DEBUG && targetEnvironment(simulator)
          Task { @MainActor in PickerObservation.record("success") }
        #endif
        message = "Files confirmed the save."
      case .failure(let error):
        #if DEBUG && targetEnvironment(simulator)
          let cancelled = (error as? CocoaError)?.code == .userCancelled
          Task { @MainActor in PickerObservation.record(cancelled ? "cancelled" : "failure") }
        #endif
        if (error as? CocoaError)?.code == .userCancelled {
          message = "Save cancelled. The JPEG is still ready."
        } else {
          message = "Files couldn’t confirm the save. Check the destination before trying again."
        }
      }
    }
  }
}
