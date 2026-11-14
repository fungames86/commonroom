// swift-tools-version: 6.0
import PackageDescription

let package = Package(
    name: "Commonroom",
    platforms: [.macOS(.v14)],
    products: [
        .executable(name: "Commonroom", targets: ["Commonroom"]),
    ],
    targets: [
        .executableTarget(
            name: "Commonroom",
            path: "native/Sources",
            swiftSettings: [
                .swiftLanguageMode(.v5),
            ]
        ),
    ]
)
