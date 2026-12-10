import Foundation
import Testing
@testable import PulseAgentCore

@Test func changesBecomeEvents() {
    let idle = SessionSnapshot(active: false, locked: false, idleSeconds: 0)
    let user = SessionSnapshot(active: true, locked: false, idleSeconds: 3)
    let locked = SessionSnapshot(active: true, locked: true, idleSeconds: 3)
    #expect(PulseEvent.change(from: nil, to: user) == nil)
    #expect(PulseEvent.change(from: idle, to: user) == .login)
    #expect(PulseEvent.change(from: user, to: idle) == .logout)
    #expect(PulseEvent.change(from: user, to: locked) == .lock)
    #expect(PulseEvent.change(from: locked, to: user) == .unlock)
    #expect(PulseEvent.change(from: locked, to: idle) == .logout)
    #expect(PulseEvent.change(from: user, to: SessionSnapshot(active: true, locked: false, idleSeconds: 99)) == nil)
}

@Test func eventMatchesTheContract() throws {
    let snap = SessionSnapshot(active: true, locked: false, idleSeconds: 42)
    let date = Date(timeIntervalSince1970: 1_799_000_000)
    let e = PulseEvent(type: .heartbeat, at: date, hostname: "LAB-MAC-01", serial: "EXAMPLE-SERIAL", snapshot: snap, version: "2027.01.04.1705")
    let o = try #require(try JSONSerialization.jsonObject(with: e.json()) as? [String: Any])
    #expect(Set(o.keys) == ["v", "type", "ts", "device", "session", "agent"])
    #expect(o["v"] as? Int == 1)
    #expect((o["ts"] as? String)?.hasSuffix("Z") == true)
    #expect((o["session"] as? [String: Any])?["idleSeconds"] as? Int == 42)
    #expect((o["agent"] as? [String: Any])?["platform"] as? String == "mac")
    #expect(Set((o["device"] as? [String: Any])?.keys ?? [:].keys) == ["hostname", "serial"])
}

@Test func seatStateMirrorsTheServer() {
    #expect(SessionSnapshot(active: false, locked: false, idleSeconds: 0).seatState == "available")
    #expect(SessionSnapshot(active: true, locked: false, idleSeconds: 10).seatState == "in_use")
    #expect(SessionSnapshot(active: true, locked: true, idleSeconds: 10).seatState == "in_use")
    #expect(SessionSnapshot(active: true, locked: false, idleSeconds: 899).seatState == "in_use")
    #expect(SessionSnapshot(active: true, locked: true, idleSeconds: 899).seatState == "in_use")
    #expect(SessionSnapshot(active: true, locked: true, idleSeconds: 900).seatState == "available")
    #expect(SessionSnapshot(active: true, locked: false, idleSeconds: 900).seatState == "available")
}

@Test func helperAcceptsOnlyThePrefsKeysAndCommands() {
    let never: (PulseSettings.Key) -> Bool = { _ in false }
    #expect(HelperPolicy.evaluate(domain: PulseConstants.domain, key: "IngestURL", kind: .string, isManaged: never) == .allow)
    #expect(HelperPolicy.evaluate(domain: "com.example.other", key: "IngestURL", kind: .string, isManaged: never) == .wrongDomain)
    #expect(HelperPolicy.evaluate(domain: PulseConstants.domain, key: "Nope", kind: .string, isManaged: never) == .unknownKey)
    #expect(HelperPolicy.evaluate(domain: PulseConstants.domain, key: "CheckInterval", kind: .string, isManaged: never) == .wrongType)
    #expect(HelperPolicy.evaluate(domain: PulseConstants.domain, key: "IngestURL", kind: nil, isManaged: { $0 == .ingestURL }) == .managed)
    #expect(HelperPolicy.evaluate(domain: PulseConstants.domain, key: "IngestKey", kind: .string, isManaged: never) == .readOnly)
    #expect(HelperPolicy.evaluate(domain: PulseConstants.domain, key: "IngestKey", kind: nil, isManaged: never) == .readOnly)
    #expect(HelperPolicy.allowsCommand(["send", "--verbose"]))
    #expect(HelperPolicy.allowsCommand(["status"]))
    #expect(!HelperPolicy.allowsCommand(["run"]))
    #expect(!HelperPolicy.allowsCommand(["send", "--other"]))
    #expect(!HelperPolicy.allowsCommand([]))
}

@Test func settingsClampToTheirRanges() {
    #expect(PulseSettings.clamp(1, PulseSettings.checkRange) == 5)
    #expect(PulseSettings.clamp(9999, PulseSettings.heartbeatRange) == 600)
    #expect(PulseSettings.int("30") == 30)
    #expect(PulseSettings.int(NSNumber(value: 45)) == 45)
}

@Test func launchdJobReadsTopLevelFields() {
    let printed = """
    system/com.example.agent = {
    \tactive count = 1
    \tstate = running
    \tpid = 412
    \tlast exit code = (never exited)
    \tendpoints = {
    \t\tstate = active
    \t}
    }
    """
    let plist: [String: Any] = ["KeepAlive": true, "ProgramArguments": ["/usr/local/bin/tool", "run"]]
    let job = LaunchdJob.make(label: "com.example.agent", title: "Agent", plist: plist, printed: printed)
    #expect(job.state == "Running")
    #expect(job.pid == 412)
    #expect(job.lastExitCode == "Never exited")
    #expect(job.schedule == "Always running, restarted if it exits")
    #expect(job.program == "/usr/local/bin/tool")
    #expect(job.arguments == ["run"])
    #expect(job.keepAlive == "Yes, restarted whenever it exits")
    #expect(job.user == "root")
    #expect(!job.runAtLoad)
    #expect(job.statusText == "Running (PID 412)")
    #expect(job.summary == "Launch daemon · Kept running · Never exited")
    var daemon = LaunchdJob.make(label: "x", title: "x", plist: ["KeepAlive": true, "RunAtLoad": true],
                                 printed: "\tstate = not running\n\tlast exit code = 0\n")
    #expect(daemon.statusText == "Loaded, not running")
    #expect(daemon.summary == "Launch daemon · At startup, kept running · Last exit 0")
    daemon.state = "Not loaded"
    #expect(daemon.statusText == "Not loaded")
    #expect(LaunchdJob.make(label: "x", title: "x", plist: nil, printed: nil).summary == "Launch daemon · Not installed")
    #expect(LaunchdJob.make(label: "x", title: "x", plist: nil, printed: nil).state == "Not installed")
    #expect(LaunchdJob.make(label: "x", title: "x", plist: plist, printed: nil).state == "Not loaded")
    #expect(LaunchdJob.schedule(["MachServices": ["x": true]]) == "On demand, when the app connects")
}

@Test func powerMessagesBecomeSleepAndWake() {
    #expect(PowerWatcher.kind(0xE000_0280) == .sleep)
    #expect(PowerWatcher.kind(0xE000_0300) == .wake)
    #expect(PowerWatcher.kind(0xE000_0270) == nil)
    #expect(PulseEvent.Kind(rawValue: "sleep") == .sleep)
}

@Test func wakeRetriesOnlyWhileTheServerIsUnreachable() async {
    func reply(_ status: Int?) -> SendResult { SendResult(at: "", type: "wake", status: status, error: status == nil ? "offline" : nil) }
    var replies = [reply(nil), reply(nil), reply(202)]
    var sends = 0
    var result = await Agent.retryUnreachable(attempts: 6, send: { sends += 1; return replies.removeFirst() }, wait: {})
    #expect(result.ok)
    #expect(sends == 3)

    sends = 0
    result = await Agent.retryUnreachable(attempts: 6, send: { sends += 1; return reply(403) }, wait: {})
    #expect(sends == 1)

    sends = 0
    result = await Agent.retryUnreachable(attempts: 6, send: { sends += 1; return reply(nil) }, wait: {})
    #expect(!result.ok)
    #expect(sends == 6)
}

private func failure(_ code: URLError.Code, _ text: String = "The Internet connection appears to be offline.") -> SendResult {
    SendResult(at: "t", type: "heartbeat", status: nil, error: text, errorCode: code.rawValue)
}
private let okResult = SendResult(at: "t", type: "heartbeat", status: 202)

@Test func sendsAreClassified() {
    #expect(SendHealth.classify(okResult) == .ok)
    for code in [URLError.Code.notConnectedToInternet, .cannotFindHost, .timedOut, .cancelled, .networkConnectionLost] {
        #expect(SendHealth.classify(failure(code)) == .transient)
    }
    #expect(SendHealth.classify(failure(.clientCertificateRequired)) == .refused)
    #expect(SendHealth.classify(SendResult(at: "t", type: "heartbeat", status: 403, error: "x")) == .refused)
    #expect(SendHealth.classify(SendResult(at: "t", type: "heartbeat", status: 401, error: "x")) == .refused)
    #expect(SendHealth.classify(SendResult(at: "t", type: "heartbeat", status: 500, error: "x")) == .failed)
    #expect(SendHealth.classify(SendResult(at: "t", type: "heartbeat", status: nil, error: "No ingest URL is set")) == .failed)
}

@Test func transientFailuresEscalateOnlyWhenSustained() {
    var h = SendHealth()
    let t0 = Date(timeIntervalSince1970: 1_800_000_000)
    #expect(h.record(failure(.timedOut), kind: .heartbeat, what: "w", at: t0).level == .info)
    #expect(h.record(failure(.timedOut), kind: .heartbeat, what: "w", at: t0 + 60).level == .info)
    #expect(h.record(failure(.timedOut), kind: .heartbeat, what: "w", at: t0 + 120).level == .warn)
    #expect(h.record(failure(.timedOut), kind: .heartbeat, what: "w", at: t0 + 180).level == .info)
    let recovered = h.record(okResult, kind: .heartbeat, what: "w", at: t0 + 240)
    #expect(recovered.level == .info)
    #expect(recovered.message?.contains("recovered") == true)
    #expect(h.failures == 0)
    #expect(h.record(okResult, kind: .heartbeat, what: "w", at: t0 + 300).message?.contains("recovered") == false)
}

@Test func longOutageWarnsByTime() {
    var h = SendHealth()
    let t0 = Date(timeIntervalSince1970: 1_800_000_000)
    #expect(h.record(failure(.notConnectedToInternet), kind: .heartbeat, what: "w", at: t0).level == .info)
    #expect(h.record(failure(.notConnectedToInternet), kind: .heartbeat, what: "w", at: t0 + 31 * 60).level == .warn)
}

@Test func lifecycleFailuresStayInfo() {
    var h = SendHealth()
    let t0 = Date(timeIntervalSince1970: 1_800_000_000)
    for kind in [PulseEvent.Kind.shutdown, .boot, .sleep, .wake, .shutdown] {
        #expect(h.record(failure(.notConnectedToInternet), kind: kind, what: "w", at: t0).level == .info)
    }
    #expect(h.failures == 0)
}

@Test func refusalWarnsOnceThenBacksOff() {
    var h = SendHealth()
    let t0 = Date(timeIntervalSince1970: 1_800_000_000)
    let refused = SendResult(at: "t", type: "heartbeat", status: 403, error: "not a seat in the catalog")
    #expect(h.record(refused, kind: .heartbeat, what: "w", at: t0).level == .warn)
    #expect(h.isBackingOff(at: t0 + 3600))
    #expect(!h.isBackingOff(at: t0 + 6 * 3600 + 1))
    #expect(h.record(refused, kind: .heartbeat, what: "w", at: t0 + 6 * 3600 + 1).level == .info)
    #expect(h.isBackingOff(at: t0 + 6 * 3600 + 2))
    #expect(h.record(okResult, kind: .heartbeat, what: "w", at: t0 + 13 * 3600).level == .info)
    #expect(!h.isBackingOff(at: t0 + 13 * 3600 + 1))
    #expect(h.record(refused, kind: .heartbeat, what: "w", at: t0 + 14 * 3600).level == .warn)
}

@Test func otherFailuresStayErrors() {
    var h = SendHealth()
    let r = SendResult(at: "t", type: "heartbeat", status: 500, error: "The server answered 500")
    #expect(h.record(r, kind: .heartbeat, what: "w", at: Date()).level == .error)
}
