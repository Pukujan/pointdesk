// Run only via mac_voice_start.py. Real offscreen AppKit/WebKit, transcriber,
// worker and model. The audio source and permission result are test inputs.
import AppKit
import WebKit

private final class AudioFixture: LiveAudioInput {
    var push: (([Int16]) -> Void)?
    func start(_ send: @escaping ([Int16]) -> Void) throws { push = send }
    func stop() { push = nil }
}

@MainActor @main
enum VoiceStart {
    static let root = Bundle.main.bundleURL.deletingLastPathComponent()
    static func check(_ ok: Bool, _ label: String) {
        if !ok { print("FAILED", label); exit(1) }
    }
    static func pause(_ ms: Int) async throws {
        try await Task.sleep(nanoseconds: UInt64(ms) * 1_000_000)
    }
    static func wait(_ label: String, _ checkReady: () -> Bool) async throws {
        for _ in 0..<900 {
            if checkReady() { return }
            try await pause(50)
        }
        check(false, label)
    }
    static func image(_ view: NSView) -> NSImage {
        view.layoutSubtreeIfNeeded()
        let rep = view.bitmapImageRepForCachingDisplay(in: view.bounds)!
        view.cacheDisplay(in: view.bounds, to: rep)
        let image = NSImage(size: view.bounds.size)
        image.addRepresentation(rep)
        return image
    }
    static func save(_ image: NSImage, _ name: String) throws {
        let rep = NSBitmapImageRep(data: image.tiffRepresentation!)!
        try rep.representation(using: .png, properties: [:])!.write(to: root.appendingPathComponent(name + ".png"))
    }
    static func main() async throws {
        let app = NSApplication.shared
        app.setActivationPolicy(.prohibited)
        check(Bundle.main.bundleIdentifier == "local.pointdesk.test.voice", "Use the disposable test bundle")
        check(Access.shared.enabled, "PointDesk access is off. Nothing changed.")
        let dir = root.appendingPathComponent("assistant")
        let profile = { AssistantState(directory: dir) }
        let fresh = AssistantState(directory: root.appendingPathComponent("empty"))
        let defaults = UserDefaults(suiteName: "local.pointdesk.test." + UUID().uuidString)!
        check(fresh.shouldWelcome(defaults: defaults, connected: false), "new user")
        check(!fresh.shouldWelcome(defaults: defaults, connected: true), "existing MCP user")
        check(!profile().shouldWelcome(defaults: defaults, connected: false), "saved providers")
        check(profile().hasAccounts && !profile().hasDefault, "no default initially")
        var panel: SetupPanel?
        var permissions = 0, starts = 0, saves = 0
        var allow = true
        let mic = AudioFixture()
        let live = LiveSession(requestMic: { permissions += 1; return allow }, createMic: { mic })
        let setup = Setup(show: { panel = $0 })
        let anchor = FloatingPanel(), card = LiveCard()
        let pill = anchor.pill
        let button = pill.subviews.compactMap { $0 as? NSButton }[2]
        let started = ProcessInfo.processInfo.systemUptime
        func time() -> Double { ProcessInfo.processInfo.systemUptime - started }
        func log(_ value: String) { print(String(format: "%.3f", time()), value); fflush(stdout) }
        var count = 0, previous = ""
        func frame(_ note: String) {
            check(!app.isActive && !anchor.isVisible && !card.isVisible && panel?.isVisible != true, "offscreen")
            let state = AccessState(enabled: true, paused: false, sessions: [])
            pill.update(state, drawing: false, duration: 0, liveStatus: live.active ? live.status : nil)
            card.display(live, near: anchor)
            let name = String(format: "%04d", count)
            log("frame \(name) \(note) \(live.status) \(live.heard) \(live.reply) \(live.notice)")
            try! save(image(pill), "pill-" + name)
            if live.active { try! save(image(card.contentView!), "live-" + name) }
            count += 1
        }
        live.changed = {
            let state = live.status + live.heard + live.reply + live.notice
            if state != previous { previous = state; frame("state") }
        }
        setup.onFinish = { check($0 == "quick", "saved setup"); saves += 1 }
        setup.onStart = { starts += 1; live.startQuick(withMic: $0) }
        pill.onLive = {
            if live.active { live.stop() }
            else { setup.requestQuick(withMic: true, state: profile()) }
        }
        defer { live.stop(); setup.dismiss() }
        frame("launch")
        button.performClick(nil)
        guard let web = panel?.contentView as? WKWebView else { check(false, "waveform opens picker"); return }
        for _ in 0..<120 {
            if (try? await web.evaluateJavaScript("document.querySelector('h1')?.textContent") as? String) == "Choose a voice model" { break }
            try await pause(50)
        }
        check(permissions == 0 && !live.active, "no microphone before selection")
        let options = try await web.evaluateJavaScript("document.querySelectorAll('select option').length")
        check(options as? Int == 2, "both existing connections")
        let idx = CommandLine.arguments[1] == "flash" ? 1 : 0
        _ = try await web.evaluateJavaScript("""
            const menu=document.querySelector("select");
            menu.selectedIndex=\(idx);menu.dispatchEvent(new Event('change'));
            document.getAnimations().forEach(a=>a.finish());scene.height=scene.target;scene.draw(52000);void 0
            """)
        try await pause(240)
        let c = WKSnapshotConfiguration()
        c.snapshotWidth = 1440
        c.afterScreenUpdates = false
        try save(try await web.takeSnapshot(configuration: c), "picker")
        frame("picker")
        try await pause(1600)
        _ = try? await web.evaluateJavaScript("document.getElementById('next').click();void 0")
        try await wait("Start voice") { live.micOn && live.accepting }
        check(profile().hasDefault && !setup.isPresented && starts == 1 && saves == 1, "activate and open in one click")
        frame("first")
        try await pause(600)
        let pcm = try Data(contentsOf: root.appendingPathComponent("speech.pcm"))
        let input = pcm.withUnsafeBytes { Array($0.bindMemory(to: Int16.self)) } + [Int16](repeating: 0, count: 16000)
        log("audio")
        let origin = time()
        for i in stride(from: 0, to: input.count, by: 320) {
            mic.push?(Array(input[i..<min(i+320, input.count)]))
            let remaining = origin + Double(i+320) / 16000.0 - time()
            if remaining > 0 { try await Task.sleep(nanoseconds: UInt64(remaining * 1e9)) }
        }
        try await wait("voice turn") { (!live.busy && !live.reply.isEmpty) || !live.notice.isEmpty }
        check(live.notice.isEmpty && !live.heard.isEmpty && live.reply.contains("63"), "spoken question and correct answer")
        frame("answer")
        try await pause(1300)
        button.performClick(nil)
        check(mic.push == nil && !live.active, "stop releases input")
        try await pause(600)
        button.performClick(nil)
        try await wait("resume session") { live.micOn && live.reply.contains("63") }
        check(!setup.isPresented && live.status == "Listening" && permissions == 2 && starts == 2 && saves == 1, "direct restart and transcript")
        frame("resume")
        try await pause(1200)
        log("end")
        button.performClick(nil)
        allow = false
        button.performClick(nil)
        try await wait("permission denied") { live.status == "Keyboard" }
        check(!live.micOn && mic.push == nil && live.accepting && live.notice.contains("Microphone"), "clear keyboard fallback")
        live.stop()
        setup.requestQuick(withMic: false, state: profile())
        try await wait("keyboard only") { live.accepting }
        check(permissions == 3 && !live.micOn && !setup.isPresented, "no permission on text entry")
        live.stop()
        // Simulate the default disappearing between the UI check and worker
        // startup. It must fail before requesting any microphone access.
        let snapshot = profile()
        let prefs = dir.appendingPathComponent("preferences.json")
        let backup = dir.appendingPathComponent("preferences.test")
        try FileManager.default.moveItem(at: prefs, to: backup)
        setup.requestQuick(withMic: true, state: snapshot)
        try await wait("stale connection") { !live.active && !live.notice.isEmpty }
        check(permissions == 3 && !live.micOn, "no microphone for missing default")
        try FileManager.default.moveItem(at: backup, to: prefs)
        log("PASS")
    }
}
