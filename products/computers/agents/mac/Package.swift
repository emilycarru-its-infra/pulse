// swift-tools-version:6.0
import PackageDescription

let package = Package(
    name: "ManagedPresenceBeacon",
    platforms: [
        .macOS(.v14)
    ],
    products: [
        .executable(name: "managedpresencebeacon", targets: ["PulseAgentApp"]),
        .library(name: "PulseAgentCore", targets: ["PulseAgentCore"])
    ],
    targets: [
        .target(name: "PulseAgentCore", path: "Sources/core"),
        .target(name: "PulseAgentCLI", dependencies: ["PulseAgentCore"], path: "Sources/cli"),
        .executableTarget(
            name: "PulseAgentApp",
            dependencies: ["PulseAgentCore", "PulseAgentCLI", "PulseAgentHelper"],
            path: "Sources/app"
        ),
        .target(name: "PulseAgentHelper", dependencies: ["PulseAgentCore"], path: "Sources/helper"),
        .testTarget(name: "PulseAgentCoreTests", dependencies: ["PulseAgentCore"], path: "Tests/PulseAgentCoreTests")
    ]
)
