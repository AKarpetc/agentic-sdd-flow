// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "BillSplit",
    platforms: [.macOS(.v13), .iOS(.v16)],
    products: [
        .library(name: "BillSplit", targets: ["BillSplit"]),
    ],
    targets: [
        .target(name: "BillSplit"),
        .testTarget(name: "BillSplitTests", dependencies: ["BillSplit"]),
    ]
)
