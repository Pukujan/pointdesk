import AppKit

@MainActor
final class Controls: NSObject, NSApplicationDelegate, NSMenuDelegate, NSWindowDelegate {
    private let access = Access.shared
    private let marker = Marker()
    private let panel = FloatingPanel()
    private let status = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private var state: AccessState?
    private var timer: Timer?
    private var shortcuts: Shortcuts?
    private var drawing = false
    private var issue: String?

    func applicationDidFinishLaunching(_ notification: Notification) {
        let duration = UserDefaults.standard.integer(forKey: "trailSeconds")
        marker.duration = TimeInterval(duration)
        marker.onExit = { [weak self] in self?.setDrawing(false) }
        panel.pill.onPower = { [weak self] in self?.toggleAccess() }
        panel.pill.onHide = { [weak self] in self?.hidePill() }
        panel.pill.onPen = { [weak self] in self?.togglePen() }
        panel.pill.onOptions = { [weak self] in
            guard let self else { return }
            let menu = NSMenu()
            self.menuNeedsUpdate(menu)
            menu.popUp(positioning: nil, at: NSPoint(x: 220, y: -4), in: self.panel.pill)
        }
        let menu = NSMenu()
        menu.delegate = self
        status.menu = menu
        shortcuts = Shortcuts { [weak self] escape in
            guard let self else { return }
            self.setDrawing(!escape && !self.drawing)
        }
        let main = NSMenu()
        let applicationMenu = NSMenu()
        let item = main.addItem(withTitle: "PointDesk", action: nil, keyEquivalent: "")
        main.setSubmenu(applicationMenu, for: item)
        applicationMenu.addItem(withTitle: "Show Controls", action: #selector(showPill), keyEquivalent: "0").target = self
        applicationMenu.addItem(withTitle: "Hide Controls", action: #selector(hidePill), keyEquivalent: "w").target = self
        applicationMenu.addItem(.separator())
        applicationMenu.addItem(withTitle: "Quit PointDesk", action: #selector(quit), keyEquivalent: "q").target = self
        NSApp.mainMenu = main
        refresh()
        showPill()
        panel.delegate = self
        let update = Timer(timeInterval: 0.5, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.refresh() }
        }
        update.tolerance = 0.1
        timer = update
        RunLoop.main.add(update, forMode: .common)
    }

    func applicationDidChangeScreenParameters(_ notification: Notification) {
        panel.reposition()
    }

    func windowDidMove(_ notification: Notification) {
        if panel.isVisible {
            UserDefaults.standard.set(NSStringFromPoint(panel.frame.origin), forKey: "pillLocation")
        }
    }

    func applicationShouldHandleReopen(_ sender: NSApplication, hasVisibleWindows flag: Bool) -> Bool {
        showPill()
        return false
    }

    func applicationDockMenu(_ sender: NSApplication) -> NSMenu? {
        let menu = NSMenu()
        configure(menu, dock: true)
        return menu
    }

    func menuNeedsUpdate(_ menu: NSMenu) {
        configure(menu, dock: false)
    }

    private func configure(_ menu: NSMenu, dock: Bool) {
        menu.removeAllItems()
        let current = access.read()
        func add(_ title: String, _ action: Selector? = nil, checked: Bool = false) -> NSMenuItem {
            let item = menu.addItem(withTitle: title, action: action, keyEquivalent: "")
            item.target = self
            item.state = checked ? .on : .off
            item.isEnabled = action != nil
            return item
        }
        _ = add(current.detail)
        for session in current.sessions {
            let row = add(session.name + " · " + session.mode)
            row.indentationLevel = 1
            if !session.last.isEmpty {
                let time = DateFormatter.localizedString(from: Date(timeIntervalSince1970: session.lastAt),
                                                        dateStyle: .none, timeStyle: .medium)
                row.toolTip = session.last.capitalized + " · " + time
            }
        }
        _ = add(current.enabled ? "Stop Agent Access" : "Start Agent Access", #selector(toggleAccess))
        menu.addItem(.separator())
        let key = shortcuts?.penReady == true ? "     ⌃⌥D" : ""
        _ = add((drawing ? "Finish Drawing" : "Draw on Screen") + key, #selector(togglePen))
        if drawing { _ = add(shortcuts?.escapeReady == true ? "Esc or right-click to finish" : "Right-click to finish") }
        if marker.hasInk { _ = add("Clear Marks", #selector(clearInk)) }
        let times = add("Fade over \(Int(marker.duration)) seconds")
        let durations = NSMenu()
        for value in [10, 15, 20] {
            let entry = durations.addItem(withTitle: "\(value) seconds", action: #selector(setDuration(_:)),
                                           keyEquivalent: "")
            entry.target = self
            entry.tag = value
            entry.state = value == Int(marker.duration) ? .on : .off
        }
        menu.setSubmenu(durations, for: times)
        times.isEnabled = true
        menu.addItem(.separator())
        _ = add(panel.isVisible ? "Hide Controls" : "Show Controls", panel.isVisible ? #selector(hidePill) : #selector(showPill))
        if !dock { _ = add("Quit PointDesk and Stop Access", #selector(quit)) }
    }

    @objc private func setDuration(_ sender: NSMenuItem) {
        marker.duration = TimeInterval(sender.tag)
        UserDefaults.standard.set(sender.tag, forKey: "trailSeconds")
        refresh(force: true)
    }

    @objc private func togglePen() { setDrawing(!drawing) }
    @objc private func clearInk() { marker.clear() }
    @objc private func showPill() {
        panel.reposition()
        panel.orderFrontRegardless()
    }
    @objc private func hidePill() {
        setDrawing(false)
        panel.orderOut(nil)
    }

    private func setDrawing(_ enabled: Bool) {
        drawing = enabled
        marker.setDrawing(enabled)
        shortcuts?.drawing(enabled)
        if enabled { panel.orderFrontRegardless() }
        refresh(force: true)
    }

    private func refresh(force: Bool = false) {
        let next = access.read()
        if !force && next == state { return }
        state = next
        panel.pill.update(next, drawing: drawing, duration: Int(marker.duration), error: issue)
        let symbol = drawing ? "pencil.tip" : (!next.enabled ? "pause.circle" :
            (!next.recent.isEmpty ? "record.circle.fill" : "cursorarrow.rays"))
        let image = NSImage(systemSymbolName: symbol, accessibilityDescription: "PointDesk")
        image?.isTemplate = true
        status.button?.image = image
        status.button?.toolTip = "PointDesk · " + next.detail
    }

    @objc private func toggleAccess() {
        do {
            try access.setEnabled(!access.enabled)
            issue = nil
        } catch {
            issue = (error as? Access.Failure) == .busy ? "Busy" : "Error"
            DispatchQueue.main.asyncAfter(deadline: .now() + 2) { [weak self] in
                self?.issue = nil
                self?.refresh(force: true)
            }
        }
        refresh(force: true)
    }

    @objc private func quit() { NSApp.terminate(nil) }
    func applicationShouldTerminate(_ sender: NSApplication) -> NSApplication.TerminateReply {
        do {
            try access.setEnabled(false)
            return .terminateNow
        } catch {
            if !access.enabled { return .terminateNow }
            let alert = NSAlert()
            alert.messageText = "PointDesk couldn’t stop agent access."
            alert.informativeText = "Closing the controls now would leave the server enabled."
            alert.addButton(withTitle: "Keep Open")
            alert.addButton(withTitle: "Quit Anyway")
            return alert.runModal() == .alertSecondButtonReturn ? .terminateNow : .terminateCancel
        }
    }
    func applicationWillTerminate(_ notification: Notification) {
        timer?.invalidate()
        shortcuts?.stop()
        marker.setDrawing(false)
        marker.clear()
        NSStatusBar.system.removeStatusItem(status)
    }
}

@main
enum PointDesk {
    @MainActor static func main() throws {
        if CommandLine.arguments.count == 3 && CommandLine.arguments[1] == "--iconset" {
            try AppIcon.write(to: URL(fileURLWithPath: CommandLine.arguments[2], isDirectory: true))
            return
        }
        let application = NSApplication.shared
        let delegate = Controls()
        application.delegate = delegate
        withExtendedLifetime(delegate) { application.run() }
    }
}
