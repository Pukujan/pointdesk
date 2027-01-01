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
        pill.onRecord = { received.append("record") }
        pill.onStopRecording = { received.append("stopRecording") }
        pill.onLive = { received.append("live") }
        pill.onPen = { received.append("pen") }
        pill.onOptions = { received.append("options") }
        pill.onHide = { received.append("hide") }
        let buttons = pill.subviews.compactMap { $0 as? NSButton }
        precondition(buttons.count == 7 && buttons[6].isHidden)
        for button in buttons.prefix(6) {
            precondition(pill.bounds.contains(button.frame))
            button.performClick(nil)
        }
        precondition(received == ["power", "record", "live", "pen", "options", "hide"])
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
        let ready = AccessState(enabled: true, paused: false, sessions: [])
        pill.onPermissions = { received.append("permissions") }
        pill.update(ready, drawing:false, duration:10, controlMissing:true)
        precondition(!buttons[6].isHidden)
        buttons[6].performClick(nil)
        precondition(received.last == "permissions")
        if CommandLine.arguments.count == 2 {
            let image = pill.bitmapImageRepForCachingDisplay(in: pill.bounds)!
            pill.cacheDisplay(in: pill.bounds, to: image)
            let folder = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
            try image.representation(using:.png, properties:[:])!.write(to: folder.appendingPathComponent("fix-access.png"))
        }
        pill.update(ready, drawing:false, duration:10, replay:.recording, controlMissing:true)
        precondition(buttons[6].isHidden)
        pill.update(ready, drawing:false, duration:10)
        precondition(buttons[6].isHidden)
        for (idx, phase) in [ReplayPhase.starting, .recording, .paused, .review].enumerated() {
            pill.update(ready, drawing: false, duration: 10, replay: phase, seconds: 123, microphone: idx == 1)
            precondition(buttons[2].isEnabled)
            buttons[2].performClick(nil)
            precondition(received.last == "live")
            precondition(buttons[1].isEnabled == (phase == .recording || phase == .paused))
            if buttons[1].isEnabled {
                buttons[1].performClick(nil)
                precondition(received.last == "record")
            }
            buttons[0].performClick(nil)
            precondition(received.last == "stopRecording")
            if CommandLine.arguments.count == 2 {
                let image = pill.bitmapImageRepForCachingDisplay(in: pill.bounds)!
                pill.cacheDisplay(in: pill.bounds, to: image)
                let output = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
                try image.representation(using: .png, properties: [:])!.write(to: output.appendingPathComponent("pill\(idx+3).png"))
            }
        }
        pill.update(ready, drawing: false, duration: 10, liveStatus: "Listening")
        precondition(buttons[1].isEnabled && buttons[2].isEnabled)
        buttons[1].performClick(nil)
        precondition(received.last == "record")
        for phase in [ReplayPhase.recording, .paused, .review] {
            pill.update(ready,drawing:false,duration:10,liveStatus:"Listening",replay:phase)
            buttons[2].performClick(nil)
            precondition(received.last == "live")
            buttons[0].performClick(nil)
            precondition(received.last == "stopRecording")
        }
        precondition(!panel.isVisible)
        print("PASS: offscreen controls, record/pause/resume/stop, review, simultaneous Live")
    }
}
