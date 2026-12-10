import Foundation

/// The reporting loop: look every check interval, send at once when someone signs in or
/// out or the screen locks or unlocks, and otherwise send a heartbeat every heartbeat
/// interval. A failed send is dropped; the next heartbeat brings the seat up to date.
public actor Agent {
    private let log = PulseLog.shared
    private var settings: PulseSettings
    private var last: SessionSnapshot?
    private var lastSent = Date.distantPast
    private let hostname = DeviceInfo.hostname()
    private let serial = DeviceInfo.serial()
    private var health = SendHealth()
    private var lastRefusal: SendResult?

    public init(settings: PulseSettings = .load()) {
        self.settings = settings
    }

    /// Looks once and sends whatever is due. `force` sends a heartbeat regardless.
    @discardableResult
    public func tick(force: Bool = false, now: Date = Date()) async -> SendResult? {
        settings = .load()
        log.verbose = settings.verboseLogging || log.verbose
        let snapshot = SessionReader.snapshot()
        let kind: PulseEvent.Kind?
        if last == nil && DeviceInfo.uptime() < 300 {
            kind = .boot
        } else if let change = PulseEvent.change(from: last, to: snapshot) {
            kind = change
        } else if force || now.timeIntervalSince(lastSent) >= Double(settings.heartbeatInterval) {
            kind = .heartbeat
        } else {
            kind = nil
        }
        last = snapshot
        guard let kind else { return nil }
        if !force, health.isBackingOff(at: now) { return nil }
        lastSent = now
        if kind == .boot { return await sendBoot(snapshot: snapshot, at: now) }
        return await send(kind, snapshot: snapshot, at: now, force: force)
    }

    public func send(_ kind: PulseEvent.Kind, snapshot: SessionSnapshot = SessionReader.snapshot(), at now: Date = Date(), force: Bool = false) async -> SendResult {
        if !force, health.isBackingOff(at: now), let lastRefusal {
            log.debug("Not sending \(kind.rawValue): paused after the server refused this device")
            return lastRefusal
        }
        let event = PulseEvent(type: kind, at: now, hostname: hostname, serial: serial, snapshot: snapshot, version: PulseConstants.version)
        let identity = DeviceIdentity.find()
        if identity == nil { log.warn("No usable Intune agent certificate in the System keychain; sending without one") }
        let result = await Sender(settings: settings, identity: identity).send(event)
        result.save()
        let what = "\(kind.rawValue) active=\(snapshot.active) locked=\(snapshot.locked) idle=\(snapshot.idleSeconds)s"
        let verdict = health.record(result, kind: kind, what: what, at: now)
        if SendHealth.classify(result) == .refused { lastRefusal = result }
        switch verdict.level {
        case .info: log.info(verdict.message ?? "")
        case .warn: log.warn(verdict.message ?? "")
        case .error: log.error(verdict.message ?? "")
        case .none: break
        }
        return result
    }

    /// Sends boot, retrying while the network is still coming up before giving up.
    @discardableResult
    public func sendBoot(snapshot: SessionSnapshot = SessionReader.snapshot(), at now: Date = Date()) async -> SendResult {
        await Agent.retryUnreachable(attempts: 12, send: { await self.send(.boot, snapshot: snapshot, at: now) }, wait: { try? await Task.sleep(for: .seconds(5)) })
    }

    /// Sends wake, retrying while the network is still coming back after resume.
    @discardableResult
    public func sendWake() async -> SendResult {
        await Agent.retryUnreachable(attempts: 6, send: { await self.send(.wake) }, wait: { try? await Task.sleep(for: .seconds(5)) })
    }

    /// Sends, and while the server could not be reached at all, waits and sends again, up to
    /// `attempts` times. A reply from the server, even an error, is final.
    nonisolated(nonsending) public static func retryUnreachable(attempts: Int, send: () async -> SendResult, wait: () async -> Void) async -> SendResult {
        var result = await send()
        var tries = 1
        while tries < attempts, !result.ok, result.status == nil {
            await wait()
            result = await send()
            tries += 1
        }
        return result
    }

    public func interval() -> Int { settings.checkInterval }
}
