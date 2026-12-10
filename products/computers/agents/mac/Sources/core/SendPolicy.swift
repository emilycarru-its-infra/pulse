import Foundation

/// How a finished send is read: a failure to reach the server is expected around boot,
/// shutdown and sleep, while a refusal from the server will repeat until something changes.
public enum SendClass: Equatable, Sendable {
    case ok
    /// The network or server could not be reached: offline, DNS, timeout, cancelled.
    case transient
    /// The server answered that this device will not be accepted (401, 403, or a client
    /// certificate it requires and did not get).
    case refused
    /// Anything else: a bad configuration, a 5xx, an unexpected error.
    case failed
}

/// What the agent should write to its log for one send, and at which level.
public struct SendVerdict: Equatable, Sendable {
    public enum Level: Equatable, Sendable { case info, warn, error, none }
    public var level: Level
    public var message: String?
}

/// Tracks send health across sends: counts consecutive failures to reach the server so the
/// log escalates only for a sustained outage, and backs off after a permanent refusal.
public struct SendHealth: Sendable {
    /// Consecutive unreachable heartbeats that raise a warning.
    public static let warnAfterFailures = 3
    /// Time without a successful send that raises a warning.
    public static let warnAfterSeconds: TimeInterval = 30 * 60
    /// How long sends pause after a refusal before the server is asked again.
    public static let refusalBackoff: TimeInterval = 6 * 60 * 60

    public private(set) var failures = 0
    public private(set) var failingSince: Date?
    public private(set) var warnedOutage = false
    public private(set) var backoffUntil: Date?
    public private(set) var refusalReason: String?
    private var loggedReason: String?

    public init() {}

    public static func classify(_ result: SendResult) -> SendClass {
        if result.ok { return .ok }
        if let status = result.status {
            return status == 401 || status == 403 ? .refused : .failed
        }
        if let code = result.errorCode {
            if code == URLError.clientCertificateRequired.rawValue || code == URLError.clientCertificateRejected.rawValue { return .refused }
            return transientCodes.contains(code) ? .transient : .failed
        }
        return .failed
    }

    private static let transientCodes: Set<Int> = Set([
        URLError.Code.notConnectedToInternet, .cannotFindHost, .dnsLookupFailed, .timedOut, .networkConnectionLost,
        .cannotConnectToHost, .internationalRoamingOff, .dataNotAllowed, .cancelled, .secureConnectionFailed,
    ].map(\.rawValue))

    /// True while sends are paused after a refusal.
    public func isBackingOff(at now: Date) -> Bool {
        guard let backoffUntil else { return false }
        return now < backoffUntil
    }

    /// Sends made as the computer goes up or down, where an unreachable network is the norm.
    public static func isLifecycle(_ kind: PulseEvent.Kind) -> Bool {
        [.boot, .shutdown, .sleep, .wake].contains(kind)
    }

    /// Takes in one result and says what to log.
    public mutating func record(_ result: SendResult, kind: PulseEvent.Kind, what: String, at now: Date) -> SendVerdict {
        switch Self.classify(result) {
        case .ok:
            let recovered = failures > 0 || backoffUntil != nil
            failures = 0; failingSince = nil; warnedOutage = false
            backoffUntil = nil; refusalReason = nil; loggedReason = nil
            let line = "Sent \(what): HTTP \(result.status ?? 0)\(result.identity.map { " as \($0)" } ?? "")"
            return SendVerdict(level: .info, message: recovered ? line + " (sending has recovered)" : line)
        case .transient:
            let reason = result.error ?? "unreachable"
            if Self.isLifecycle(kind) {
                return SendVerdict(level: .info, message: "Could not send \(what): \(reason)")
            }
            failures += 1
            if failingSince == nil { failingSince = now }
            let long = now.timeIntervalSince(failingSince ?? now) >= Self.warnAfterSeconds
            if !warnedOutage && (failures >= Self.warnAfterFailures || long) {
                warnedOutage = true
                return SendVerdict(level: .warn, message: "Could not send \(what): \(reason) (\(failures) sends in a row have failed)")
            }
            return SendVerdict(level: .info, message: "Could not send \(what): \(reason)")
        case .refused:
            let reason = result.error ?? "refused"
            backoffUntil = now.addingTimeInterval(Self.refusalBackoff)
            refusalReason = reason
            if loggedReason == reason {
                return SendVerdict(level: .info, message: "Could not send \(what): \(reason); still refused, pausing sends again")
            }
            loggedReason = reason
            let hours = Int(Self.refusalBackoff / 3600)
            return SendVerdict(level: .warn, message: "The server refused this device: \(reason). Pausing sends for \(hours) hours; the agent asks again then, or at next start")
        case .failed:
            return SendVerdict(level: .error, message: "Could not send \(what): \(result.error ?? "unknown error")")
        }
    }
}
