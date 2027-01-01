import AppKit
import ApplicationServices
import AVFoundation

// Always run the checks inside the menu app. A shell-launched helper can have
// an entirely different set of grants. No pixels, audio or keystrokes are read.
struct MacGrants: Equatable, Codable {
    let accessibility, keyboard, screen, microphone: Bool
    var canControl: Bool { accessibility && keyboard }

    static func current() -> Self {
        Self(accessibility: AXIsProcessTrusted(), keyboard: CGPreflightPostEventAccess(),
             screen: CGPreflightScreenCaptureAccess(),
             microphone: AVCaptureDevice.authorizationStatus(for: .audio) == .authorized)
    }
    static let changed = Notification.Name("local.pointdesk.controls.refresh-permissions")
    static let bundle = "local.pointdesk.controls"
    static var version: String {
        Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev"
    }
    struct Report: Codable {
        let pid: Int32
        let version: String
        let time: TimeInterval
        let grants: MacGrants
        let enabled, busy: Bool
    }

    func report(in root: URL, enabled: Bool, busy: Bool) {
        let report = Report(pid: getpid(), version: Self.version, time: Date().timeIntervalSince1970,
                            grants: self, enabled: enabled, busy: busy)
        do {
            let fm = FileManager.default
            try fm.createDirectory(at: root, withIntermediateDirectories: true,
                                   attributes: [.posixPermissions: 0o700])
            var st = stat()
            guard lstat(root.path, &st) == 0, st.st_uid == geteuid(), st.st_mode & S_IFMT == S_IFDIR,
                  st.st_mode & 0o077 == 0 else { return }
            let file = root.appendingPathComponent("mac-access.json")
            try JSONEncoder().encode(report).write(to: file, options: .atomic)
            try fm.setAttributes([.posixPermissions: 0o600], ofItemAtPath: file.path)
        } catch {
            NSLog("PointDesk could not save its local access status.")
        }
    }

    enum Pane: String { case access = "Accessibility", recording = "ScreenCapture", mic = "Microphone" }
    @MainActor static func settings(_ pane: Pane) -> Bool {
        guard let url = URL(string:"x-apple.systempreferences:com.apple.preference.security?Privacy_" + pane.rawValue)
        else { return false }
        return NSWorkspace.shared.open(url)
    }
    // Only called after the user clicks Allow. Never ask on launch or Refresh.
    static func requestControl() {
        if !AXIsProcessTrusted() {
            let key = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
            _ = AXIsProcessTrustedWithOptions([key:true] as CFDictionary)
        } else if !CGPreflightPostEventAccess() {
            _ = CGRequestPostEventAccess()
        }
    }
    static func resetAccessibility() async -> Bool {
        guard Bundle.main.bundleIdentifier == bundle, !AXIsProcessTrusted() else { return false }
        return await Task.detached {
            let process = Process()
            process.executableURL = URL(fileURLWithPath: "/usr/bin/tccutil")
            process.arguments = ["reset","Accessibility",bundle]
            process.standardOutput = FileHandle.nullDevice
            process.standardError = FileHandle.nullDevice
            do { try process.run() } catch { return false }
            process.waitUntilExit()
            return process.terminationStatus == 0
        }.value
    }
}

private final class PermissionsBackground: NSView {
    override func draw(_ dirtyRect: NSRect) {
        (window?.backgroundColor ?? .windowBackgroundColor).setFill()
        bounds.fill()
    }
}

// System glass buttons can lose their title in an inactive utility window.
// Keep NSButton keyboard navigation and accessibility, with our own contrast.
private final class PermissionButton: NSButton {
    var highlightedAction = false { didSet { needsDisplay = true } }

    override func draw(_ dirtyRect: NSRect) {
        let primary = highlightedAction
        let bg = primary ? NSColor(srgbRed:1,green:0.77,blue:0.56,alpha:1) :
            NSColor(srgbRed:0.245,green:0.19,blue:0.285,alpha:1)
        let fg = primary ? NSColor(srgbRed:0.15,green:0.075,blue:0.12,alpha:1) : .white
        bg.withAlphaComponent(isHighlighted ? 0.68 : isEnabled ? 1 : 0.45).setFill()
        NSBezierPath(roundedRect:bounds.insetBy(dx:1,dy:1), xRadius:11,yRadius:11).fill()
        let attrs: [NSAttributedString.Key:Any] = [
            .font: NSFont.systemFont(ofSize:13,weight:primary ? .semibold : .medium),
            .foregroundColor: fg.withAlphaComponent(isEnabled ? 1 : 0.6)
        ]
        let size = title.size(withAttributes:attrs)
        title.draw(at:NSPoint(x:(bounds.midX - size.width/2).rounded(),
                              y:(bounds.midY - size.height/2).rounded()), withAttributes:attrs)
    }
}

@MainActor
final class PermissionWindow: NSWindow, NSWindowDelegate {
    struct Actions {
        var read: () -> MacGrants = MacGrants.current
        var open: @MainActor (MacGrants.Pane) -> Bool = MacGrants.settings
        var ask: () -> Void = MacGrants.requestControl
        var reset: () async -> Bool = MacGrants.resetAccessibility
        var confirm: @MainActor (NSWindow) async -> Bool = { window in
            let alert = NSAlert()
            alert.messageText = "Reset PointDesk Accessibility?"
            alert.informativeText = "Use this if PointDesk is already on in Settings but control still fails. Only this app’s Accessibility entry will be cleared. macOS will ask you to allow it again."
            alert.addButton(withTitle:"Cancel")
            alert.addButton(withTitle:"Reset Accessibility").hasDestructiveAction = true
            return await alert.beginSheetModal(for: window) == .alertSecondButtonReturn
        }
    }

    private let actions: Actions
    var onCheck: ((MacGrants) -> Void)?
    private let accent = NSColor(srgbRed:1,green:0.77,blue:0.56,alpha:1)
    private let mint = NSColor(srgbRed:0.47,green:0.88,blue:0.74,alpha:1)
    private let muted = NSColor(srgbRed:0.80,green:0.76,blue:0.84,alpha:1)
    private let headline = NSTextField(labelWithString:"")
    private let help = NSTextField(wrappingLabelWithString:"")
    private let stamp = NSTextField(labelWithString:"")
    private var rows = [NSTextField]()
    private var controls = [String:PermissionButton]()
    private var timer: Timer?
    private var isResetting = false
    private var message: String?
    private(set) var latest: MacGrants?

    init(actions: Actions = .init()) {
        self.actions = actions
        super.init(contentRect:NSRect(x:0,y:0,width:478,height:425),
                   styleMask:[.titled,.closable,.fullSizeContentView],backing:.buffered,defer:false)
        title = "PointDesk Permissions"
        titleVisibility = .hidden
        titlebarAppearsTransparent = true
        isReleasedWhenClosed = false
        appearance = NSAppearance(named:.darkAqua)
        backgroundColor = NSColor(srgbRed:0.13,green:0.082,blue:0.16,alpha:1)
        isMovableByWindowBackground = true
        delegate = self
        let root = PermissionsBackground(frame:contentView!.bounds)
        contentView = root
        func label(_ field:NSTextField,_ x:CGFloat,_ y:CGFloat,_ w:CGFloat,_ h:CGFloat,
                   _ size:CGFloat,_ weight:NSFont.Weight,_ color:NSColor) {
            field.frame = NSRect(x:x,y:y,width:w,height:h)
            field.font = .systemFont(ofSize:size,weight:weight)
            field.textColor = color
            root.addSubview(field)
        }
        func button(_ id:String,_ name:String,_ x:CGFloat,_ y:CGFloat,_ width:CGFloat) {
            let b=PermissionButton(title:name,target:self,action:#selector(chosen(_:)))
            b.identifier=NSUserInterfaceItemIdentifier(id)
            b.isBordered = false
            b.setButtonType(.momentaryChange)
            b.controlSize = .regular
            b.frame=NSRect(x:x,y:y,width:width,height:32)
            b.font = .systemFont(ofSize:13,weight:.medium)
            controls[id]=b
            root.addSubview(b)
        }
        label(NSTextField(labelWithString:"PointDesk  ·  "+MacGrants.version),24,367,320,19,13,.semibold,accent)
        label(headline,23,326,430,32,24,.bold,.white)
        label(help,24,274,433,48,13,.regular,muted)
        let names=["Accessibility","Keyboard input","Screen Recording","Microphone"]
        let symbols=["hand.point.up.left","keyboard","rectangle.inset.filled","mic"]
        for i in names.indices {
            let y=250-CGFloat(i)*48
            let line=NSBox(frame:NSRect(x:24,y:y+8,width:430,height:1))
            line.boxType = .separator
            root.addSubview(line)
            let icon=NSImageView(frame:NSRect(x:25,y:y-27,width:21,height:21))
            icon.image=NSImage(systemSymbolName:symbols[i],accessibilityDescription:nil)
            icon.contentTintColor=muted
            root.addSubview(icon)
            label(NSTextField(labelWithString:names[i]),57,y-28,152,21,14,.medium,.white)
            let field=NSTextField(labelWithString:"")
            label(field,213,y-27,103,19,12,.semibold,.white)
            rows.append(field)
            button("row\(i)","Settings…",326,y-33,132)
        }
        button("reset","Reset Accessibility…",18,15,165)
        button("refresh","Refresh",348,15,110)
        controls["refresh"]?.keyEquivalent="r"
        controls["refresh"]?.keyEquivalentModifierMask = [.command]
        stamp.alignment = .right
        label(stamp,182,20,162,20,11,.regular,muted)
    }
    func present() {
        message=nil
        refresh()
        if !isVisible { center() }
        makeKeyAndOrderFront(nil)
        NSApp.activate()
    }
    func windowDidBecomeKey(_ notification: Notification) { refresh() }
    func windowWillClose(_ notification: Notification) {
        timer?.invalidate()
        timer=nil
    }
    func refresh(manual: Bool = false) {
        let value=actions.read()
        if manual || value != latest { message=nil }
        latest=value
        onCheck?(value)
        headline.stringValue = value.canControl ? "Mac control is ready" :
            (value.accessibility ? "Keyboard input needs access" : "Allow Mac control")
        help.stringValue = message ?? (value.canControl ?
            "PointDesk can use controls and type. Screen Recording and Microphone are separate permissions." :
            (value.accessibility ? "Open Accessibility settings and check PointDesk. Then return here and refresh." :
            "Turn on PointDesk in Accessibility. If it’s already on and Refresh still shows Off, use Reset Accessibility."))
        let flags=[value.accessibility,value.keyboard,value.screen,value.microphone]
        for (i,allowed) in flags.enumerated() {
            let waiting = i==1 && !value.accessibility && !allowed
            let state = waiting ? "Needs access" : allowed ? "Allowed" : "Off"
            rows[i].stringValue = (allowed ? "✓  " : "•  ") + state
            rows[i].textColor = allowed ? mint : accent
            let b = controls["row\(i)"]!
            b.title = waiting ? "Accessibility…" : (i<2 && !allowed ? "Allow…" : "Settings…")
            b.isEnabled = !isResetting
            b.highlightedAction = !value.canControl && i==(value.accessibility ? 1 : 0)
            b.setAccessibilityLabel(b.title+" "+["Accessibility","Keyboard input","Screen Recording","Microphone"][i])
        }
        controls["reset"]?.isHidden = value.accessibility
        controls["reset"]?.isEnabled = !isResetting
        controls["refresh"]?.isEnabled = !isResetting
        controls["refresh"]?.highlightedAction = value.canControl
        stamp.stringValue = "Checked " + DateFormatter.localizedString(from:Date(), dateStyle:.none, timeStyle:.medium)
    }
    private func watchReturn() {
        timer?.invalidate()
        let until=Date().addingTimeInterval(120)
        timer=Timer.scheduledTimer(withTimeInterval:2,repeats:true) { [weak self] t in
            MainActor.assumeIsolated {
                guard let self,self.isVisible,Date()<until else { t.invalidate(); return }
                if !self.isResetting { self.refresh() }
            }
        }
    }
    @objc private func chosen(_ sender:NSButton) {
        guard !isResetting, let item=sender.identifier?.rawValue else {return}
        switch item {
        case "refresh": refresh(manual:true)
        case "reset":
            isResetting=true
            refresh()
            Task { [weak self] in
                guard let self else {return}
                defer { isResetting=false;refresh() }
                guard !actions.read().accessibility, await actions.confirm(self),
                      !actions.read().accessibility else {return}
                if await actions.reset() {
                    message="Entry cleared. Click Allow and turn on PointDesk when macOS asks."
                } else {
                    message="macOS couldn’t reset the entry. Open Accessibility settings and remove only PointDesk, then add it again."
                }
            }
        case "row0","row1","row2","row3":
            let value=actions.read()
            if (item=="row0" && !value.accessibility) || (item=="row1" && value.accessibility && !value.keyboard) {
                actions.ask()
                message="Approve PointDesk in macOS. If no prompt appears, open Accessibility in System Settings → Privacy & Security."
            } else {
                let pane:MacGrants.Pane = item=="row2" ? .recording : item=="row3" ? .mic : .access
                if !actions.open(pane) { message="Open System Settings → Privacy & Security to check PointDesk." }
            }
            refresh()
            watchReturn()
        default: break
        }
    }
}
