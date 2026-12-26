// Built twice from one executable: a non-UI launcher and its temporary AppKit fixture.
import AppKit

private func mark(_ file: String, in root: URL) {
    try? Data().write(to: root.appendingPathComponent(file), options: .atomic)
}

private func identifier(_ root: URL) -> String {
    "org.pointdesk.installer-sample." + root.lastPathComponent
}

// LaunchServices can start a regular UI app without making it active. Keep the
// observer alive until it exits. Do not record the names of other apps or windows.
private func launch(_ root: URL) {
    let appURL = root.appendingPathComponent("Sample.app")
    let space = NSWorkspace.shared
    let id = identifier(root)
    guard UUID(uuidString: root.lastPathComponent) != nil,
          Bundle(url: appURL)?.bundleIdentifier == id,
          NSRunningApplication.runningApplications(withBundleIdentifier: id).isEmpty,
          let original = space.frontmostApplication?.processIdentifier else { exit(1) }

    let token = space.notificationCenter.addObserver(
        forName: NSWorkspace.didActivateApplicationNotification, object: nil, queue: .main
    ) { note in
        let active = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
        if active?.processIdentifier != original { mark("focus-changed", in: root) }
    }
    defer { space.notificationCenter.removeObserver(token) }
    let config = NSWorkspace.OpenConfiguration()
    config.activates = false
    config.addsToRecentItems = false
    config.promptsUserIfNeeded = false
    config.createsNewApplicationInstance = true
    config.allowsRunningApplicationSubstitution = false
    var launched: NSRunningApplication?
    space.openApplication(at: appURL, configuration: config) { app, _ in
        guard let app, app.bundleIdentifier == id,
              app.bundleURL?.resolvingSymlinksInPath().path == appURL.path else { exit(1) }
        launched = app
    }
    let deadline = ProcessInfo.processInfo.systemUptime + 30
    while ProcessInfo.processInfo.systemUptime < deadline {
        RunLoop.main.run(until: Date(timeIntervalSinceNow: 0.04))
        if space.frontmostApplication?.processIdentifier != original { mark("focus-changed", in: root) }
        guard let app = launched else { continue }
        if app.isTerminated { return }
        let matches = NSRunningApplication.runningApplications(withBundleIdentifier: id)
        guard matches.count == 1, matches[0].processIdentifier == app.processIdentifier else {
            mark("invalid-target", in: root)
            return
        }
        if !FileManager.default.fileExists(atPath: root.appendingPathComponent("bound").path) {
            mark("bound", in: root)
        }
    }
    exit(1)
}

private final class Sample: NSObject, NSApplicationDelegate {
    private let root = Bundle.main.bundleURL.deletingLastPathComponent().resolvingSymlinksInPath()
    private let field = NSTextField(frame: NSRect(x: 20, y: 96, width: 240, height: 26))
    private var window: NSWindow!

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard UUID(uuidString: root.lastPathComponent) != nil,
              Bundle.main.bundleIdentifier == identifier(root) else { NSApp.terminate(nil); return }
        let size = NSRect(x: 30, y: 100, width: 280, height: 170)
        window = NSWindow(contentRect: size, styleMask: [.titled, .closable, .miniaturizable],
                          backing: .buffered, defer: false)
        window.title = "PointDesk " + root.lastPathComponent.prefix(8)
        window.isRestorable = false
        window.isReleasedWhenClosed = false
        field.placeholderString = "Sample text"
        field.setAccessibilityLabel("Sample text")
        let button = NSButton(title: "Check sample", target: self, action: #selector(check))
        button.frame = NSRect(x: 60, y: 35, width: 160, height: 38)
        window.contentView?.addSubview(field)
        window.contentView?.addSubview(button)
        window.orderBack(nil)
        mark("ready", in: root)
        let deadline = ProcessInfo.processInfo.systemUptime + 24
        Timer.scheduledTimer(withTimeInterval: 0.05, repeats: true) { [root] _ in
            let stop = ["stop", "focus-changed", "invalid-target"].contains {
                FileManager.default.fileExists(atPath: root.appendingPathComponent($0).path)
            }
            if stop || ProcessInfo.processInfo.systemUptime >= deadline { NSApp.terminate(nil) }
        }
    }

    @objc private func check() {
        let expected = "sample-" + root.lastPathComponent.suffix(8)
        mark(field.stringValue == expected ? "verified" : "wrong-value", in: root)
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        mark("focus-changed", in: root)
        NSApp.terminate(nil)
    }

    func applicationWillTerminate(_ notification: Notification) {
        mark("closed", in: root)
    }
}

@main
private struct Fixture {
    static func main() {
        if CommandLine.arguments.dropFirst().first == "--launch" {
            let executable = URL(fileURLWithPath: CommandLine.arguments[0]).resolvingSymlinksInPath()
            launch(executable.deletingLastPathComponent())
        } else if Bundle.main.bundleURL.pathExtension == "app" {
            let app = NSApplication.shared
            let sample = Sample()
            app.delegate = sample
            withExtendedLifetime(sample) { app.run() }
        }
    }
}
