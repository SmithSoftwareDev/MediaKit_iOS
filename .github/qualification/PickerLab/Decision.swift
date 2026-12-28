// A measurement is not an interaction. Counts saturate at two (ambiguous).
struct Exposure: Equatable {
  let cancel, wrapper, children, save, fields: Int
  let cancelHit, wrapperHit, saveHit, boundField, clear: Bool

  var profile: String {
    [cancel, wrapper, children, save, fields].map { String(min(2, $0)) }.joined()
      + [cancelHit, wrapperHit, saveHit, boundField, clear].map { $0 ? "1" : "0" }.joined()
  }

  func allows(saving: Bool) -> Bool {
    guard fields == 1, boundField, clear, save == 1, saveHit,
      cancel + wrapper <= 1, children == 0,
      !cancelHit || cancel == 1, !wrapperHit || wrapper == 1
    else { return false }
    // Never promote a grouping element or a descendant guessed from geometry.
    return saving || (cancel == 1 && cancelHit && wrapper == 0)
  }
}
