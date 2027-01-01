import AppKit

/// Invoked only by update_mac.py. Never activates a window or requests a grant.
@main enum UpdateMonitor {
    static func main() throws {
        let installed = FileManager.default.homeDirectoryForCurrentUser
            .appendingPathComponent("Applications/PointDesk.app").standardizedFileURL
        let apps = NSRunningApplication.runningApplications(withBundleIdentifier:MacGrants.bundle)
        let op = CommandLine.arguments.last
        let state = Access.shared.read()
        if op == "restore-enabled" {
            // Normal quit disables the local master switch. Only the installer
            // restoring a previously enabled session takes this branch.
            guard apps.isEmpty, state.recent.isEmpty,
                  !FileManager.default.fileExists(atPath:Access.shared.root.appendingPathComponent("replay/agent.sock").path)
            else { exit(7) }
            if !state.enabled { try Access.shared.setEnabled(true) }
            return
        }
        guard !apps.isEmpty else { exit(2) }
        guard apps.count == 1, let app = apps.first,
              app.bundleURL?.standardizedFileURL.path == installed.path,
              app.executableURL?.standardizedFileURL.path == installed.appendingPathComponent("Contents/MacOS/PointDesk").path
        else { exit(3) }
        let pid = app.processIdentifier
        if op == "refresh" {
            DistributedNotificationCenter.default().postNotificationName(
                MacGrants.changed, object:nil, userInfo:nil, deliverImmediately:true)
            return
        }
        // Read geometry only. Older versions do not have a health report.
        let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly,.excludeDesktopElements],
                                                 kCGNullWindowID) as? [[String:Any]]
        let extraWindows = windows?.contains { win in
            guard (win[kCGWindowOwnerPID as String] as? Int32) == pid else { return false }
            guard let rect=win[kCGWindowBounds as String] as? [String:Any] else { return true }
            return rect["Width"] as? Int != 366 || rect["Height"] as? Int != 46
        } ?? true
        let busy = extraWindows || !state.recent.isEmpty
        switch op {
        case "stop":
            guard CommandLine.arguments.count == 3, Int32(CommandLine.arguments[1]) == pid,
                  app.isFinishedLaunching, !busy, app.terminate() else { exit(4) }
            let deadline = Date(timeIntervalSinceNow:10)
            while !app.isTerminated && deadline.timeIntervalSinceNow > 0 {
                RunLoop.current.run(until:Date(timeIntervalSinceNow:0.05))
            }
            if !app.isTerminated { exit(5) }
        case "status":
            let result: [String:Any] = ["pid":pid, "ready":app.isFinishedLaunching,
                "enabled":state.enabled, "paused":state.paused, "busy":busy]
            try FileHandle.standardOutput.write(contentsOf: JSONSerialization.data(withJSONObject:result))
        default: exit(6)
        }
    }
}
