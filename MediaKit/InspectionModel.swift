import Foundation
import Observation

@MainActor @Observable
final class InspectionModel {
  enum State: Equatable {
    case empty
    case reading
    case preview(Inspection)
    case rejected(InspectionError)
  }

  private(set) var state: State = .empty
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

  /// Dismissing Files leaves the last preview intact.
  func select(_ result: Result<[URL], Error>) async {
    guard state != .reading else { return }
    let previous = state
    do {
      let urls = try result.get()
      guard !urls.isEmpty else { return }
      guard urls.count == 1 else { throw InspectionError.unavailable }
      state = .reading
      let inspection = try await inspect(urls[0])
      try Task.checkCancellation()
      state = .preview(inspection)
    } catch is CancellationError {
      state = previous
    } catch let error as CocoaError where error.code == .userCancelled {
      state = previous
    } catch let error as InspectionError {
      state = .rejected(error)
    } catch {
      state = .rejected(.unavailable)
    }
  }
}
