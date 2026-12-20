// swift-tools-version: 6.0

import PackageDescription

let package = Package(
  name: "MediaKitCore",
  products: [
    .library(name: "MediaKitCore", targets: ["MediaKitCore"])
  ],
  targets: [
    .target(name: "MediaKitCore"),
    .testTarget(name: "MediaKitCoreTests", dependencies: ["MediaKitCore"]),
  ]
)
