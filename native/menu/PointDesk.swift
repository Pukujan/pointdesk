import AppKit

@MainActor
final class Controls: NSObject, NSApplicationDelegate, NSMenuDelegate, NSWindowDelegate {
    private let access = Access.shared
    private let marker = Marker()
    private let panel = FloatingPanel()
    private let live = LiveSession()
    private let setup = Setup()
    private let permissions = PermissionWindow()
    private var grants = MacGrants.current()
    private var lastBusy: Bool?
    private var busyForUpdate: Bool {
        live.active || replay.phase != .off || replay.checking || drawing ||
            setup.isPresented || permissions.isVisible
    }
    private func publishAccess() {
        let busy = busyForUpdate
        lastBusy = busy
        grants.report(in: access.root.appendingPathComponent("health"), enabled: access.enabled, busy: busy)
    }
    private let replay = ReplaySession()
    private let card = LiveCard()
    private let status = NSStatusBar.system.statusItem(withLength: NSStatusItem.variableLength)
    private var state: AccessState?
    private var timer: Timer?
    private var shortcuts: Shortcuts?
    private var drawing = false
    private var issue: String?
    private var recordingIssue: String?
    private var recordingCheck: String?
    private var showCheckResult = false
    private var checkRequested = false

    func applicationDidFinishLaunching(_ notification: Notification) {
        permissions.onCheck = { [weak self] latest in
            guard let self else { return }
            self.grants = latest
            self.publishAccess()
            self.refresh(force: true)
        }
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(refreshPermissions(_:)),
            name: MacGrants.changed, object: nil, suspensionBehavior: .deliverImmediately)
        NSWorkspace.shared.notificationCenter.addObserver(self, selector:#selector(settingsClosed(_:)),
            name:NSWorkspace.didDeactivateApplicationNotification, object:nil)
        panel.pill.onPermissions = { [weak self] in self?.showPermissions() }
        let duration = UserDefaults.standard.integer(forKey: "trailSeconds")
        marker.duration = TimeInterval(duration)
        marker.onPenUp = { [weak self] ink, time in self?.replay.penUp(ink, at: time) }
        replay.changed = { [weak self] in
            if self?.replay.phase == .starting {
                self?.recordingIssue = nil
                self?.recordingCheck = nil
                self?.showCheckResult = false
            }
            self?.refresh(force: true)
        }
        replay.checkedFrames = { [weak self] count in
            self?.recordingCheck = "Screen check passed · \(count) frames captured and cleared"
            self?.showCheckResult = true
            self?.refresh(force: true)
            DispatchQueue.main.asyncAfter(deadline: .now() + 3) { [weak self] in
                self?.showCheckResult = false
                self?.refresh(force: true)
            }
        }
        // A system consent sheet may still be on screen when enumeration
        // returns an error. Never cover it with another modal.
        replay.problem = { [weak self] message in
            self?.recordingIssue = message
            self?.refresh(force: true)
        }
        for name in [NSWorkspace.willSleepNotification, NSWorkspace.screensDidSleepNotification,
                     NSWorkspace.sessionDidResignActiveNotification] {
            NSWorkspace.shared.notificationCenter.addObserver(self, selector: #selector(screenUnavailable(_:)), name: name, object: nil)
        }
        DistributedNotificationCenter.default().addObserver(self, selector: #selector(screenUnavailable(_:)),
            name: Notification.Name("com.apple.screenIsLocked"), object: nil)
        panel.pill.onRecord = { [weak self] in self?.toggleRecording() }
        panel.pill.onStopRecording = { [weak self] in self?.stopRecording() }
        marker.onExit = { [weak self] in self?.setDrawing(false) }
        live.changed = { [weak self] in self?.refresh(force: true) }
        card.endLive = { [weak self] in self?.endLive() }
        card.control = { [weak self] in
            guard let self else {return}
            if !self.live.quick {self.live.silence()}
            else {self.live.interrupt()}
        }
        setup.onFinish = { [weak self] mode in
            UserDefaults.standard.set(mode, forKey:"assistantMode")
            self?.refresh(force:true)
        }
        setup.onStart = { [weak self] microphone in
            guard let self, self.access.enabled, !self.live.active else { return }
            self.showPill()
            self.live.startQuick(withMic: microphone)
        }
        card.submit = { [weak self] text in self?.live.submit(text) }
        panel.pill.onLive = { [weak self] in self?.toggleLive() }
        panel.pill.onPower = { [weak self] in self?.toggleAccess() }
        panel.pill.onHide = { [weak self] in self?.hidePill() }
        panel.pill.onPen = { [weak self] in self?.togglePen() }
        panel.pill.onOptions = { [weak self] in
            guard let self else { return }
            let menu = NSMenu()
            self.menuNeedsUpdate(menu)
            menu.popUp(positioning: nil, at: NSPoint(x: 292, y: -4), in: self.panel.pill)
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
        let edit = NSMenu(title: "Edit")
        main.setSubmenu(edit, for: main.addItem(withTitle: "Edit", action: nil, keyEquivalent: ""))
        for (label, action, key) in [("Cut", "cut:", "x"), ("Copy", "copy:", "c"),
                                     ("Paste", "paste:", "v"), ("Select All", "selectAll:", "a")] {
            edit.addItem(withTitle: label, action: NSSelectorFromString(action), keyEquivalent: key)
        }
        NSApp.mainMenu = main
        permissions.refresh()
        showPill()
        panel.delegate = self
        let connected = !(state?.sessions.isEmpty ?? true)
        if AssistantState().shouldWelcome(connected: connected) { setup.present(.welcome) }
        let update = Timer(timeInterval: 0.5, repeats: true) { [weak self] _ in
            MainActor.assumeIsolated { self?.refresh() }
        }
        update.tolerance = 0.1
        timer = update
        RunLoop.main.add(update, forMode: .common)
        if CommandLine.arguments.dropFirst().elementsEqual(["--check-recording"]) {
            checkRecording()
        }
    }

    func applicationDidChangeScreenParameters(_ notification: Notification) {
        replay.discard()
        panel.reposition()
    }

    @objc private func screenUnavailable(_ note: Notification) { live.stop();setup.dismiss();replay.discard() }

    func windowDidMove(_ notification: Notification) {
        if panel.isVisible {
            if card.isVisible { card.align(to: panel) }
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
        permissions.refresh()
        _ = add("Mac Permissions…", #selector(showPermissions))
        if !live.active { _ = add("Set up PointDesk…",#selector(openSetup)) }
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
        if current.enabled {
            switch replay.phase {
            case .off:
                if let recordingIssue {
                    _ = add(recordingIssue)
                    if replay.needsAccess {
                        _ = add("Open Screen Recording Settings…", #selector(recordingSettings))
                    }
                    menu.addItem(.separator())
                }
                _ = add("Share replay with connected agents")
                _ = add("Record Screen · Last 5 Minutes", #selector(toggleRecording))
                _ = add("Record Screen with Microphone", #selector(recordWithMic))
                _ = add("Share a Display Once…", #selector(shareDisplayOnce))
                _ = add("Check Screen Recording · 4s, Private", #selector(checkRecording))
                if let recordingCheck { _ = add(recordingCheck) }
            case .starting:
                _ = add("Cancel Recording", #selector(discardRecording))
            case .recording, .paused:
                if replay.checking {
                    _ = add("Cancel Private Screen Check", #selector(discardRecording))
                    break
                }
                let paused = replay.phase == .paused
                _ = add(replay.microphone ? "Screen + Microphone" : "Screen Only")
                _ = add(paused ? "Resume Recording" : "Pause Recording", #selector(toggleRecording))
                _ = add("Stop Recording and Review", #selector(stopRecording))
                _ = add("Discard Recording", #selector(discardRecording))
                if paused { _ = add("Clears after 5 minutes paused") }
            case .review:
                _ = add("Ready for agent review · Clears after 5 minutes")
                _ = add("Discard Recording", #selector(discardRecording))
            }
            menu.addItem(.separator())
        }
        if current.enabled {
            _ = add("On Demand", #selector(endLive), checked: !live.active)
            let profile = AssistantState()
            let label = profile.hasDefault ? "Start Quick Tasks with Mic" :
                (profile.hasAccounts ? "Choose Voice Model…" : "Set Up Quick Tasks…")
            _ = add(live.active ? "End Live" : label, #selector(toggleLive))
            if live.quick {
                _ = add(live.modelName)
                if live.usesPlan { _ = add("Manage ChatGPT Usage…",#selector(usage)) }
                _ = add("New Chat",#selector(newChat))
                let chats=NSMenu()
                for row in live.sessions {
                    guard let id=row["id"] as? String,let title=row["title"] as? String else {continue}
                    let entry=chats.addItem(withTitle:title,action:#selector(resumeChat(_:)),keyEquivalent:"")
                    entry.representedObject=id
                    entry.target=self
                    entry.state = id == live.currentSession ? .on : .off
                }
                if chats.items.isEmpty {chats.addItem(withTitle:"No saved chats yet",action:nil,keyEquivalent:"")}
                menu.setSubmenu(chats,for:add("Sessions"))
                if live.currentSession != nil { _ = add("Delete Current Chat…",#selector(deleteChat)) }
                let notes=NSMenu()
                for note in live.memories {
                    let entry=notes.addItem(withTitle:"Forget · " + String(note.prefix(65)),action:#selector(forgetNote(_:)),keyEquivalent:"")
                    entry.toolTip=note
                    entry.representedObject=note
                    entry.target=self
                }
                if notes.items.isEmpty {notes.addItem(withTitle:"Say “Remember…” to save a preference",action:nil,keyEquivalent:"")}
                menu.setSubmenu(notes,for:add("Memory"))
            } else {
                if !live.active && profile.hasAccounts { _ = add("Quick Tasks with Keyboard",#selector(startText)) }
                if !live.active { _ = add("Local Live · LFM3…",#selector(startLocal)) }
                if live.active && live.accepting { _ = add("Clear Local Conversation", #selector(clearLive)) }
                let voices = NSMenu()
                for (index, voice) in LiveSession.voices.enumerated() {
                    let entry = voices.addItem(withTitle: voice.1, action: #selector(setVoice(_:)), keyEquivalent: "")
                    entry.target = self
                    entry.tag = index
                    entry.state = voice.0 == live.voice ? .on : .off
                }
                menu.setSubmenu(voices, for: add("Live Voice"))
                if live.working {
                    _ = add("Cancel Codex Task", #selector(cancelCoding))
                } else {
                    _ = add(live.project.map { "Codex Project · " + $0.lastPathComponent + "…" }
                           ?? "Choose Codex Project…", #selector(selectProject))
                }
                if !live.coding.isEmpty { _ = add("View Codex Status…", #selector(showResult)) }
            }
        }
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
        let hide = replay.phase == .off ? "Hide Controls" : "Hide Controls and Discard Recording"
        _ = add(panel.isVisible ? hide : "Show Controls", panel.isVisible ? #selector(hidePill) : #selector(showPill))
        if !dock { _ = add("Quit PointDesk and Stop Access", #selector(quit)) }
    }

    @objc private func setDuration(_ sender: NSMenuItem) {
        marker.duration = TimeInterval(sender.tag)
        UserDefaults.standard.set(sender.tag, forKey: "trailSeconds")
        refresh(force: true)
    }

    @objc private func showPermissions() { permissions.present() }

    @objc private func settingsClosed(_ note: Notification) {
        guard let app = note.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication,
              app.bundleIdentifier == "com.apple.systempreferences" else { return }
        permissions.refresh()
    }

    @objc private func refreshPermissions(_ note: Notification) {
        permissions.refresh(manual: true)
    }

    @objc private func recordingSettings() {
        if let url = URL(string: "x-apple.systempreferences:com.apple.preference.security?Privacy_ScreenCapture") {
            NSWorkspace.shared.open(url)
        }
    }
    @objc private func checkRecording() {
        guard replay.phase == .off, access.enabled, !checkRequested else { return }
        checkRequested = true
        defer { checkRequested = false }
        panel.pill.checkRecordButton()
    }
    @objc private func toggleRecording() {
        switch replay.phase {
        case .off: showPill(); replay.start(microphone: false, diagnostic: checkRequested)
        case .recording: replay.pause(finish: false)
        case .paused: replay.resume()
        default: break
        }
    }
    @objc private func recordWithMic() {
        guard replay.phase == .off else { return }
        showPill()
        replay.start(microphone: true)
    }
    @objc private func shareDisplayOnce() {
        guard replay.phase == .off else { return }
        showPill()
        replay.start(microphone: false, chooseDisplay: true)
    }
    @objc private func stopRecording() {
        if replay.phase == .review || replay.phase == .starting { replay.discard() }
        else { replay.pause(finish: true) }
    }
    @objc private func discardRecording() { replay.discard() }
    @objc private func openSetup() { if !live.active {setup.present()} }
    @objc private func usage() {AssistantRuntime.usage()}
    @objc private func newChat(){live.history("new")}
    @objc private func resumeChat(_ item:NSMenuItem){if let id=item.representedObject as? String {live.history("select",id:id)}}
    @objc private func forgetNote(_ item:NSMenuItem){if let note=item.representedObject as? String {live.history("forget",id:note)}}
    @objc private func deleteChat(){
        guard let id=live.currentSession else {return}
        let confirm=NSAlert()
        confirm.messageText="Delete this chat from this Mac?"
        confirm.addButton(withTitle:"Cancel")
        confirm.addButton(withTitle:"Delete")
        if confirm.runModal() == .alertSecondButtonReturn {live.history("delete",id:id)}
    }
    @objc private func startLocal() {
        if setup.isPresented { setup.present(); return }
        guard !live.active else {return}
        showPill()
        live.start(withMic:true)
    }
    @objc private func toggleLive() {
        if live.active { endLive() }
        else { startQuick(withMic: true) }
    }
    @objc private func startText() {
        startQuick(withMic: false)
    }
    private func startQuick(withMic: Bool) {
        guard access.enabled, !live.active else { return }
        setup.requestQuick(withMic: withMic)
    }
    @objc private func endLive() { live.stop() }
    @objc private func setVoice(_ item: NSMenuItem) { live.voice = LiveSession.voices[item.tag].0 }
    @objc private func clearLive() { live.clear() }
    @objc private func cancelCoding() { live.cancelCoding() }
    @objc private func selectProject() {
        let picker = NSOpenPanel()
        picker.canChooseDirectories = true
        picker.canChooseFiles = false
        picker.directoryURL = live.project
        picker.prompt = "Choose Project"
        picker.message = "“Ask Codex to…” sends the request to a separate Codex CLI conversation in this folder. Visual requests include the current screen."
        if picker.runModal() == .OK { live.project = picker.url }
    }
    @objc private func showResult() {
        let alert = NSAlert()
        alert.messageText = live.working ? "Codex is working" : "Codex"
        alert.informativeText = live.coding
        alert.runModal()
    }
    @objc private func togglePen() { setDrawing(!drawing) }
    @objc private func clearInk() { marker.clear() }
    @objc private func showPill() {
        panel.reposition()
        panel.orderFrontRegardless()
    }
    @objc private func hidePill() {
        replay.discard()
        live.stop()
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
        if !next.enabled && live.active { live.stop(); return }
        let previous = replay.elapsed
        replay.tick()
        if state?.enabled != next.enabled || lastBusy != busyForUpdate { publishAccess() }
        if !force && next == state && previous == replay.elapsed { return }
        state = next
        let problem = next.enabled ? recordingIssue : nil
        let label = problem == nil ? nil : (replay.needsAccess ? "Allow" : "Failed")
        let result = next.enabled && showCheckResult ? recordingCheck : nil
        panel.pill.update(next, drawing: drawing, duration: Int(marker.duration), error: issue ?? label,
                          liveStatus: live.active ? live.status : nil, replay: replay.phase,
                          seconds: replay.elapsed, microphone: replay.microphone,
                          recordingIssue: problem, checking: replay.checking, checkResult: result,
                          controlMissing: !grants.canControl)
        card.display(live, near: panel)
        let symbol = replay.phase == .recording ? "record.circle" : live.active ? "waveform" : drawing ? "pencil.tip" : (!next.enabled ? "pause.circle" :
            (!next.recent.isEmpty ? "record.circle.fill" : "cursorarrow.rays"))
        let image = NSImage(systemSymbolName: symbol, accessibilityDescription: "PointDesk")
        image?.isTemplate = true
        status.button?.image = image
        status.button?.toolTip = "PointDesk · " + (problem ?? result ?? next.detail)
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
        replay.discard()
        live.stop()
        timer?.invalidate()
        NSWorkspace.shared.notificationCenter.removeObserver(self)
        DistributedNotificationCenter.default().removeObserver(self)
        setup.dismiss()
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
        if CommandLine.arguments == [CommandLine.arguments[0], "--quick-input"] {
            Task { @MainActor in await QuickInput.run(); exit(0) }
            dispatchMain()
        }
        let application = NSApplication.shared
        let delegate = Controls()
        application.delegate = delegate
        withExtendedLifetime(delegate) { application.run() }
    }
}
