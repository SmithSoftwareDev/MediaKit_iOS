import Foundation

/// Limit the encoder's interchange format to one sequential scan. Pass through
/// only coding tables, frame and scan data. Rebuild the color marker ourselves.
enum JPEGContainer {
  static func sanitized(_ encoded: Data, profile: Data) throws -> Data {
    try process(encoded, profile: profile, verifying: false)
  }

  static func verify(_ bytes: Data, profile: Data) throws {
    _ = try process(bytes, profile: profile, verifying: true)
  }

  private static func process(_ bytes: Data, profile: Data, verifying: Bool) throws -> Data {
    let invalid = ConversionError.validation
    guard !profile.isEmpty, profile.count <= 65_519,
      bytes.starts(with: [0xff, 0xd8]), bytes.suffix(2) == Data([0xff, 0xd9])
    else { throw invalid }
    // ICC_PROFILE, NUL, sequence number, chunk count, standard sRGB profile.
    let length = 16 + profile.count
    // JFIF 1.01, square pixels, no density unit or thumbnail.
    var header = Data([
      0xff, 0xd8, 0xff, 0xe0, 0, 16, 0x4a, 0x46, 0x49, 0x46, 0,
      1, 1, 0, 0, 1, 0, 1, 0, 0, 0xff, 0xe2, UInt8(length >> 8), UInt8(length & 255),
    ])
    header.append(contentsOf: "ICC_PROFILE".utf8)
    header.append(contentsOf: [0, 1, 1])
    header.append(profile)
    if verifying && !bytes.starts(with: header) { throw invalid }

    var cursor = bytes.startIndex + (verifying ? header.count : 2)
    let end = bytes.endIndex - 2
    var frame = false
    while cursor < end {
      guard end - cursor >= 4, bytes[cursor] == 0xff else { throw invalid }
      let marker = bytes[cursor + 1]
      let count = Int(bytes[cursor + 2]) * 256 + Int(bytes[cursor + 3])
      guard count >= 2, count <= end - cursor - 2 else { throw invalid }
      let next = cursor + count + 2
      switch marker {
      case 0xe0...0xef, 0xfe:
        // Discard all APP and comment segments, including EXIF, IPTC, XMP and thumbnails.
        guard !verifying else { throw invalid }
      case 0xc0, 0xc4, 0xdb, 0xdd, 0xda:
        if marker == 0xc0 {
          guard !frame, count == 17, bytes[cursor + 4] == 8, bytes[cursor + 9] == 3,
            (1...2048).contains(Int(bytes[cursor + 5]) * 256 + Int(bytes[cursor + 6])),
            (1...2048).contains(Int(bytes[cursor + 7]) * 256 + Int(bytes[cursor + 8]))
          else { throw invalid }
          frame = true
        }
        if marker == 0xda {
          guard frame, count == 12, next < end, bytes[cursor + 4] == 3,
            bytes[(next - 3)..<next].elementsEqual([0, 63, 0])
          else { throw invalid }
          // Only byte stuffing and restart markers can occur in the entropy stream.
          var index = next
          while index < end {
            if bytes[index] == 0xff {
              index += 1
              guard index < end, bytes[index] == 0 || (0xd0...0xd7).contains(bytes[index])
              else { throw invalid }
            }
            index += 1
          }
          if !verifying { header.append(bytes[cursor...]) }
          return header
        }
        if !verifying { header.append(bytes[cursor..<next]) }
      default: throw invalid
      }
      cursor = next
    }
    throw invalid
  }
}
