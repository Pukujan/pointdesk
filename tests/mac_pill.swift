import AppKit

// Offscreen test, no application activation or actual user input.
@main
enum PillTest {
    @MainActor static func main() throws {
        _ = NSApplication.shared
        NSApp.setActivationPolicy(.prohibited)
        let panel = FloatingPanel()
        precondition(!panel.canBecomeKey && !panel.canBecomeMain && !panel.isVisible)
        let pill = panel.pill
        var received: [String] = []
        pill.onPower = { received.append("power") }
        pill.onPen = { received.append("pen") }
        pill.onOptions = { received.append("options") }
        pill.onHide = { received.append("hide") }
        let buttons = pill.subviews.compactMap { $0 as? NSButton }
        precondition(buttons.count == 4)
        for button in buttons {
            precondition(pill.bounds.contains(button.frame))
            button.performClick(nil)
        }
        precondition(received == ["power", "pen", "options", "hide"])
        for (index, sample) in [("Ready", true, false, ""), ("Stopped", false, false, ""),
                                ("Snapshot", true, true, "capture")].enumerated() {
            let state = AccessState(enabled: sample.1, paused: false, sessions: [], recent: sample.3)
            precondition(state.caption == sample.0)
            pill.update(state, drawing: sample.2, duration: 15)
            guard CommandLine.arguments.count == 2 else { continue }
            let image = pill.bitmapImageRepForCachingDisplay(in: pill.bounds)!
            pill.cacheDisplay(in: pill.bounds, to: image)
            let folder = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
            try image.representation(using: .png, properties: [:])!.write(to: folder.appendingPathComponent("pill\(index).png"))
        }
        precondition(!panel.isVisible)
        print("PASS: non-activating panel, all four button callbacks and three UI states")
    }
}
