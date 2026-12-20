import Foundation
import MediaKitCore

/// Image I/O can expose only the primary raster of a more complex asset.
/// Admit a small, positively identified HEIF subset before trusting that raster.
struct StillContainer {
  let dimensions: PixelDimensions
  let color: Color
  let orientation: ImageOrientation?
  let exifOrientation: ImageOrientation?

  enum Color: Equatable {
    case standard(ImageColorSpace)
    case icc(Data)
  }

  init(_ bytes: Data) throws {
    let top = try boxes(bytes)
    guard top.allSatisfy({ ["ftyp", "meta", "mdat", "free"].contains($0.kind) }),
      try top.one("ftyp").prefix(4).elementsEqual("heic".utf8),
      try !top.one("mdat").isEmpty
    else { throw InspectionError.uncertain }

    let meta = try boxes(top.one("meta").dropFirst(4))
    guard meta.allSatisfy({ ["hdlr", "pitm", "iloc", "iinf", "iprp", "iref"].contains($0.kind) })
    else { throw InspectionError.uncertain }
    let primary = try meta.one("pitm")
    let info = try meta.one("iinf")
    guard primary.count == 6, primary.first == 0, info.count >= 6, info.first == 0
    else { throw InspectionError.uncertain }
    let items = try boxes(info.dropFirst(6))
    guard items.count == integer(info.dropFirst(4).prefix(2)),
      items.allSatisfy({ $0.kind == "infe" && $0.body.count >= 12 && $0.body.first == 2 })
    else { throw InspectionError.malformed }
    let images = items.filter { $0.body.dropFirst(8).prefix(4).elementsEqual("hvc1".utf8) }
    let exif = items.filter { $0.body.dropFirst(8).prefix(4).elementsEqual("Exif".utf8) }
    guard images.count == 1, exif.count <= 1, images.count + exif.count == items.count,
      images[0].body.dropFirst(4).prefix(2) == primary.suffix(2)
    else { throw InspectionError.rejected(.unsupportedContent(.auxiliaryData)) }

    let ids = items.map { integer($0.body.dropFirst(4).prefix(2)) }
    guard Set(ids).count == ids.count, !ids.contains(0) else { throw InspectionError.malformed }
    if !exif.isEmpty || meta.contains(where: { $0.kind == "iref" }) {
      let refs = try meta.one("iref")
      let links = try boxes(refs.dropFirst(4))
      guard refs.first == 0, links.count == 1, let tag = exif.first,
        try links.one("cdsc") == tag.body.dropFirst(4).prefix(2) + Data([0, 1]) + primary.suffix(2)
      else { throw InspectionError.uncertain }
    }
    let payload = try top.one("mdat")
    let locations = try Self.checkLocations(
      meta.one("iloc"), ids: ids,
      payload: (payload.startIndex - bytes.startIndex)..<(payload.endIndex - bytes.startIndex))

    let group = try boxes(meta.one("iprp"))
    let properties = try boxes(group.one("ipco"))
    let association = try group.one("ipma")
    // One property list, associated in full with the one primary item.
    guard group.count == 2, association.count == 11 + properties.count,
      association.prefix(8) == Data([0, 0, 0, 0, 0, 0, 0, 1]),
      association.dropFirst(8).prefix(2) == primary.suffix(2),
      association.dropFirst(10).first.map(Int.init) == properties.count,
      association.dropFirst(11).enumerated().allSatisfy({ Int($0.element & 127) == $0.offset + 1 }),
      properties.allSatisfy({ ["hvcC", "ispe", "pixi", "colr", "irot", "imir"].contains($0.kind) })
    else { throw InspectionError.uncertain }

    let size = try properties.one("ispe")
    guard size.count == 12, size.prefix(4) == Data(count: 4) else {
      throw InspectionError.malformed
    }
    dimensions = PixelDimensions(
      width: integer(size.dropFirst(4).prefix(4)), height: integer(size.suffix(4)))
    let codec = try properties.one("hvcC")
    guard codec.count >= 23, codec.first == 1 else { throw InspectionError.malformed }
    let depth = codec.dropFirst(17).prefix(2).map { 8 + Int($0 & 7) }
    guard depth == [8, 8] else { throw InspectionError.rejected(.unsupportedBitDepth(depth.first)) }
    if properties.contains(where: { $0.kind == "pixi" }) {
      guard try properties.one("pixi") == Data([0, 0, 0, 0, 3, 8, 8, 8])
      else { throw InspectionError.uncertain }
    }
    color = try Self.readColor(properties.one("colr"))
    orientation = try Self.transform(properties)
    if let item = exif.first {
      let id = integer(item.body.dropFirst(4).prefix(2))
      guard let range = locations[id] else { throw InspectionError.malformed }
      exifOrientation = try Self.readExif(bytes.dropFirst(range.lowerBound).prefix(range.count))
      if let orientation, let exifOrientation, orientation != exifOrientation {
        throw InspectionError.rejected(.unknownOrientation)
      }
    } else {
      exifOrientation = nil
    }
  }

  // Version 0, one contiguous extent per item, no external references or base offsets.
  private static func checkLocations(_ bytes: Data, ids: [Int], payload: Range<Int>) throws
    -> [Int: Range<Int>]
  {
    guard bytes.count == 8 + ids.count * 14,
      bytes.prefix(6) == Data([0, 0, 0, 0, 0x44, 0]),
      integer(bytes.dropFirst(6).prefix(2)) == ids.count
    else { throw InspectionError.uncertain }
    var remaining = Set(ids)
    var ranges: [Int: Range<Int>] = [:]
    for index in ids.indices {
      let entry = bytes.dropFirst(8 + 14 * index)
      let start = integer(entry.dropFirst(6).prefix(4))
      let length = integer(entry.dropFirst(10).prefix(4))
      let extent = start..<(start + length)
      let id = integer(entry.prefix(2))
      guard remaining.remove(id) != nil,
        entry.dropFirst(2).prefix(4) == Data([0, 0, 0, 1]),
        !extent.isEmpty, payload.contains(start), extent.upperBound <= payload.upperBound,
        !ranges.values.contains(where: { $0.overlaps(extent) })
      else { throw InspectionError.malformed }
      ranges[id] = extent
    }
    return ranges
  }

  // Image I/O can present a merged orientation. Check the primary EXIF IFD
  // independently, without following unrelated metadata or thumbnail pointers.
  private static func readExif(_ item: Data) throws -> ImageOrientation? {
    guard item.count >= 4 else { throw InspectionError.malformed }
    let offset = integer(item.prefix(4))
    guard offset <= item.count - 4 else { throw InspectionError.malformed }
    let tiff = item.dropFirst(4 + offset)
    let little = tiff.starts(with: [0x49, 0x49])
    guard tiff.count >= 8, little || tiff.starts(with: [0x4d, 0x4d])
    else { throw InspectionError.malformed }
    func field(_ start: Int, _ length: Int) -> Int {
      let bytes = tiff.dropFirst(start).prefix(length)
      return little ? bytes.reversed().reduce(0) { ($0 << 8) | Int($1) } : integer(bytes)
    }
    let directory = field(4, 4)
    guard field(2, 2) == 42, directory >= 8, directory <= tiff.count - 6
    else { throw InspectionError.malformed }
    let count = field(directory, 2)
    guard count <= (tiff.count - directory - 6) / 12 else { throw InspectionError.malformed }
    var result: ImageOrientation?
    for index in 0..<count {
      let entry = directory + 2 + 12 * index
      guard field(entry, 2) == 0x0112 else { continue }
      guard result == nil, field(entry + 2, 2) == 3, field(entry + 4, 4) == 1,
        let value = ImageOrientation(rawValue: field(entry + 8, 2))
      else { throw InspectionError.rejected(.unknownOrientation) }
      result = value
    }
    return result
  }

  private static func readColor(_ bytes: Data) throws -> Color {
    let value = bytes.dropFirst(4)
    switch String(decoding: bytes.prefix(4), as: UTF8.self) {
    case "nclx" where value.count == 7:
      let transfer = integer(value.dropFirst(2).prefix(2))
      if transfer == 16 || transfer == 18 {
        throw InspectionError.rejected(.unsupportedDynamicRange(.hdr))
      }
      guard transfer == 13, [1, 5, 6].contains(integer(value.dropFirst(4).prefix(2)))
      else { throw InspectionError.rejected(.unsupportedDynamicRange(.unknown)) }
      switch integer(value.prefix(2)) {
      case 1: return .standard(.sRGB)
      case 12: return .standard(.displayP3)
      default: throw InspectionError.rejected(.unsupportedColorSpace(.other))
      }
    case "prof", "rICC":
      guard (128...1_048_576).contains(value.count), integer(value.prefix(4)) == value.count
      else { throw InspectionError.malformed }
      return .icc(value)
    default: throw InspectionError.rejected(.unsupportedColorSpace(.unknown))
    }
  }

  private static func transform(_ boxes: [Box]) throws -> ImageOrientation? {
    var rotation = 0
    var mirror: UInt8?
    let transforms = boxes.filter { $0.kind == "irot" || $0.kind == "imir" }
    guard !transforms.isEmpty else { return nil }
    for box in transforms {
      guard box.body.count == 1, let value = box.body.first else { throw InspectionError.malformed }
      if box.kind == "irot" {
        // HEIF specifies counterclockwise quarter turns. Require rotation before reflection.
        guard mirror == nil, value <= 3 else { throw InspectionError.uncertain }
        _ = try boxes.one("irot")
        rotation = Int(value)
      } else {
        guard mirror == nil, value <= 1 else { throw InspectionError.uncertain }
        mirror = value
      }
    }
    let orientations: [ImageOrientation]
    switch mirror {
    // ISO/IEC 23008-12:2022 §6.5.12 exchanges rows for 0 and columns for 1,
    // in the coordinate system produced by any preceding rotation.
    case 0: orientations = [.downMirrored, .leftMirrored, .upMirrored, .rightMirrored]
    case 1: orientations = [.upMirrored, .rightMirrored, .downMirrored, .leftMirrored]
    default: orientations = [.up, .left, .down, .right]
    }
    return orientations[rotation]
  }
}

private struct Box {
  let kind: String
  let body: Data
}

extension Array where Element == Box {
  fileprivate func one(_ kind: String) throws -> Data {
    let matches = filter { $0.kind == kind }
    guard matches.count == 1 else { throw InspectionError.uncertain }
    return matches[0].body
  }
}

// Only ordinary, explicitly sized boxes. Bound the work even for adversarial files.
private func boxes(_ bytes: Data) throws -> [Box] {
  var rest = bytes
  var result: [Box] = []
  while !rest.isEmpty {
    guard result.count < 64, rest.count >= 8 else { throw InspectionError.malformed }
    let size = integer(rest.prefix(4))
    guard size >= 8, size <= rest.count else { throw InspectionError.malformed }
    let kind = String(decoding: rest.dropFirst(4).prefix(4), as: UTF8.self)
    result.append(Box(kind: kind, body: rest.prefix(size).dropFirst(8)))
    rest = rest.dropFirst(size)
  }
  return result
}

// Only called with fields of at most four bytes on 64-bit platforms.
private func integer(_ bytes: Data) -> Int {
  bytes.reduce(0) { ($0 << 8) | Int($1) }
}
