import Foundation
import Observation

@MainActor @Observable
final class InspectionModel {
  enum State: Equatable {
    case empty
    case reading
    case preview(Inspection)
    case rejected(InspectionError)
    case converting
    case cancelled(Inspection)
    case failed(Inspection, ConversionError)
    case ready(JPEGOutput)
  }

  private(set) var state: State = .empty
  private var worker: Task<JPEGOutput, Error>?
  private var selectionID = UUID()
  private(set) var cancelling = false

  var busy: Bool { state == .reading || worker != nil }

  private let inspect: (URL) async throws -> Inspection

  init(inspect: @escaping (URL) async throws -> Inspection) {
    self.inspect = inspect
  }

  #if DEBUG && targetEnvironment(simulator)
    func inspectFixture(_ data: Data) {
      do {
        state = .preview(try ImageInspector.inspect(data: data))
      } catch {
        state = .rejected(error as? InspectionError ?? .unavailable)
      }
    }
  #endif

  func convert(using encode: @escaping @Sendable (Inspection) throws -> JPEGOutput) async {
    guard !busy else { return }
    let selection: Inspection
    switch state {
    case .preview(let image), .cancelled(let image), .failed(let image, _): selection = image
    default: return
    }

    let id = selectionID
    state = .converting
    let job = Task.detached(priority: .userInitiated) {
      try Task.checkCancellation()
      return try encode(selection)
    }
    worker = job
    defer {
      worker = nil
      cancelling = false
    }
    let result = await withTaskCancellationHandler {
      await job.result
    } onCancel: {
      job.cancel()
    }
    // Only this selection may publish a completed result. Cancellation also
    // wins if it arrived during a synchronous Image I/O call.
    guard id == selectionID else { return }
    guard !job.isCancelled, !Task.isCancelled else {
      state = .cancelled(selection)
      return
    }
    switch result {
    case .success(let output): state = .ready(output)
    case .failure(is CancellationError): state = .cancelled(selection)
    case .failure(let error): state = .failed(selection, error as? ConversionError ?? .encode)
    }
  }

  func cancel() {
    guard let worker else { return }
    cancelling = true
    worker.cancel()
  }

  func clear() {
    selectionID = UUID()
    cancel()
    state = .empty
  }

  /// Dismissing Files leaves the last preview intact.
  func select(_ result: Result<[URL], Error>) async {
    guard state != .reading else { return }
    let urls: [URL]
    switch result {
    case .failure(is CancellationError): return
    case .failure(let error as CocoaError) where error.code == .userCancelled: return
    case .failure:
      clear()
      state = .rejected(.unavailable)
      return
    case .success(let picked): urls = picked
    }
    guard !urls.isEmpty else { return }
    let previous = state == .converting ? State.empty : state
    clear()
    guard urls.count == 1 else {
      state = .rejected(.unavailable)
      return
    }
    let id = selectionID
    state = .reading
    do {
      let inspection = try await inspect(urls[0])
      guard id == selectionID else { return }
      try Task.checkCancellation()
      state = .preview(inspection)
    } catch {
      guard id == selectionID else { return }
      if error is CancellationError || (error as? CocoaError)?.code == .userCancelled {
        state = previous
      } else {
        state = .rejected(error as? InspectionError ?? .unavailable)
      }
    }
  }
}
