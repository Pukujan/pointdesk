import AppKit

// Exercise real AppKit controls, with no UI activation or TCC writes.
@main enum TestPermissions {
    @MainActor static func main() async throws {
        _ = NSApplication.shared
        NSApp.setActivationPolicy(.prohibited)
        let blocked = MacGrants(accessibility:false, keyboard:false, screen:true, microphone:true)
        let all = MacGrants(accessibility:true, keyboard:true, screen:true, microphone:true)
        var value = blocked
        var opened = [MacGrants.Pane]()
        var requests = 0, resets = 0, reports = 0
        var confirm = false, succeed = true
        let panel = PermissionWindow(actions:.init(
            read: { value }, open: { opened.append($0); return true }, ask: { requests += 1 },
            reset: { resets += 1; return succeed }, confirm: { _ in confirm }
        ))
        let root = panel.contentView!
        let buttons = root.subviews.compactMap { $0 as? NSButton }
        let fields = root.subviews.compactMap { $0 as? NSTextField }
        func button(_ id:String) -> NSButton {
            buttons.first { $0.identifier?.rawValue == id }!
        }
        func click(_ id:String) {
            let control = button(id)
            precondition(!control.isHidden && control.isEnabled)
            control.performClick(nil)
        }
        func picture(_ name:String) throws {
            guard CommandLine.arguments.count == 2 else { return }
            root.layoutSubtreeIfNeeded()
            let rep = root.bitmapImageRepForCachingDisplay(in:root.bounds)!
            root.cacheDisplay(in:root.bounds,to:rep)
            try rep.representation(using:.png,properties:[:])!.write(to:
                URL(fileURLWithPath:CommandLine.arguments[1]).appendingPathComponent(name + ".png"))
        }

        panel.onCheck = { precondition($0 == value); reports += 1 }
        panel.refresh()
        precondition(!panel.isVisible && !button("reset").isHidden && requests == 0)
        precondition(button("row0").title == "Allow…" && button("row1").title == "Accessibility…")
        try picture("Permissions")
        click("refresh")
        precondition(requests == 0 && resets == 0 && reports == 2 && opened.isEmpty)
        click("row0")
        precondition(requests == 1)
        for i in 1...3 { click("row\(i)") }
        precondition(opened == [.access, .recording, .mic])
        click("reset")
        try await Task.sleep(nanoseconds:50_000_000)
        precondition(resets == 0 && button("refresh").isEnabled)
        confirm = true
        succeed = false
        click("reset")
        try await Task.sleep(nanoseconds:50_000_000)
        precondition(resets == 1 && fields.contains { $0.stringValue.contains("couldn’t reset") })
        succeed = true
        click("reset")
        try await Task.sleep(nanoseconds:50_000_000)
        precondition(resets == 2 && fields.contains { $0.stringValue.contains("Entry cleared") })
        value = MacGrants(accessibility:true,keyboard:false,screen:false,microphone:false)
        panel.windowDidBecomeKey(Notification(name:NSWindow.didBecomeKeyNotification))
        precondition(button("reset").isHidden && button("row1").title == "Allow…")
        click("row1")
        precondition(requests == 2)
        value = all
        click("refresh")
        precondition(panel.latest?.canControl == true && button("reset").isHidden && !panel.isVisible)
        precondition(requests == 2 && resets == 2 && fields.contains { $0.stringValue.contains("control is ready") })
        try picture("Permissions-approved-simulation")
        click("row0")
        precondition(requests == 2 && opened.last == .access)
        let dir = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? FileManager.default.removeItem(at:dir) }
        all.report(in:dir,enabled:false,busy:true)
        let file = dir.appendingPathComponent("mac-access.json")
        let contents = try Data(contentsOf:file)
        let report = try JSONDecoder().decode(MacGrants.Report.self,from:contents)
        let mode = try FileManager.default.attributesOfItem(atPath:file.path)[.posixPermissions] as! NSNumber
        precondition(report.grants == all && report.busy && !report.enabled && report.pid == getpid() && mode.intValue == 0o600)
        print("PASS: settings, allow, cancel, reset result, return, refresh, permission transitions and private status file")
    }
}
