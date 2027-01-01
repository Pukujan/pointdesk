// Built twice from one executable: a non-UI launcher and its temporary AppKit fixture.
import AppKit
import ImageIO

// The fixture uses a green field. Check the returned JPEG in memory, so an
// all-black frame with just the pointer ring cannot pass as a working capture.
private func verifyImage() -> Bool {
    let bytes = FileHandle.standardInput.readDataToEndOfFile()
    guard let source = CGImageSourceCreateWithData(bytes as CFData, nil),
          let image = CGImageSourceCreateImageAtIndex(source, 0, nil),
          let space = CGColorSpace(name: CGColorSpace.sRGB) else { return false }
    var pixels = [UInt8](repeating: 0, count: 320 * 180 * 4)
    return pixels.withUnsafeMutableBytes { data in
        guard let context = CGContext(data: data.baseAddress, width: 320, height: 180,
                                      bitsPerComponent: 8, bytesPerRow: 320 * 4, space: space,
                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else { return false }
        context.interpolationQuality = .medium
        context.draw(image, in: CGRect(x: 0, y: 0, width: 320, height: 180))
        return stride(from: 0, to: data.count, by: 4).contains { i in
            data[i] < 95 && data[i+1] > 145 && data[i+2] < 125
        }
    }
}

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

// A reactive editor. AXValue alone cannot populate this application's draft.
private final class Draft: NSView {
    var onEdit: ((String) -> Void)?
    private var rendered = ""
    override func accessibilityValue() -> Any? { rendered }
    override func setAccessibilityValue(_ value: Any?) {}
    override func accessibilitySelectedText() -> String? { "" }
    override func accessibilitySelectedTextRange() -> NSRange { NSRange(location: rendered.utf16.count, length: 0) }
    override func setAccessibilitySelectedText(_ text: String?) {
        rendered = text ?? ""
        onEdit?(rendered)
    }
    override func isAccessibilitySelectorAllowed(_ selector: Selector) -> Bool {
        ["setAccessibilityValue:", "setAccessibilitySelectedText:"].contains(NSStringFromSelector(selector))
            || super.isAccessibilitySelectorAllowed(selector)
    }
}

private final class Motion: NSView {
    var fillColour: NSColor = .black
    override func draw(_ dirtyRect: NSRect) {
        fillColour.setFill()
        bounds.fill()
    }
}

private final class Sample: NSObject, NSApplicationDelegate {
    private let root = Bundle.main.bundleURL.deletingLastPathComponent().resolvingSymlinksInPath()
    private let field = NSTextField(frame: NSRect(x: 20, y: 96, width: 240, height: 26))
    private var window: NSWindow!
    private var keys: [String] = []
    private var decoy: NSTextField?

    private var cover: NSWindow?
    private var draft = ""
    private var sent = 0
    private var page: NSView?
    private var send: NSButton?

    private func makeMotion() {
        let cover = NSWindow(contentRect: NSRect(x: 20, y: 94, width: 310, height: 190),
                             styleMask: [.titled,.closable,.miniaturizable], backing: .buffered, defer: false)
        cover.title = "Cover"
        cover.isRestorable = false
        cover.ignoresMouseEvents = true
        cover.isReleasedWhenClosed = false
        self.cover = cover
        for (owner, colour) in [(window!, NSColor(srgbRed: 0.04, green: 0.91, blue: 0.19, alpha: 1)),
                                 (cover, NSColor(srgbRed: 0.94, green: 0.06, blue: 0.94, alpha: 1))] {
            owner.backgroundColor = .black
            let bar = Motion(frame: NSRect(x: 0, y: 99, width: 45, height: 60))
            bar.fillColour = colour
            owner.contentView?.addSubview(bar)
            Timer.scheduledTimer(withTimeInterval: 0.08, repeats: true) { _ in
                bar.setFrameOrigin(NSPoint(x: (Int(bar.frame.minX) + 17) % 220, y: 99))
                bar.needsDisplay = true
                bar.window?.displayIfNeeded()
            }
        }
        cover.orderBack(nil)
        installDocument()
    }

    private func installDocument() {
        page?.removeFromSuperview()
        let web = NSView(frame: NSRect(x: 0, y: 0, width: 275, height: 90))
        web.setAccessibilityElement(true)
        web.setAccessibilityRole(NSAccessibility.Role(rawValue: "AXWebArea"))
        web.setAccessibilityURL(URL(string: "https://fixture.invalid/same-url"))
        window.contentView?.addSubview(web)
        page = web
        for n in 0..<180 {
            let other = NSButton(title: "Other \(n)", target: nil, action: nil)
            other.frame = NSRect(x: 0, y: 0, width: 40, height: 12)
            web.addSubview(other)
        }
        let button = NSButton(title: "Send", target: self, action: #selector(submit))
        button.frame = NSRect(x: 175, y: 50, width: 70, height: 30)
        button.isEnabled = false
        web.addSubview(button)
        send = button
        let editor = Draft(frame: NSRect(x: 5, y: 52, width: 150, height: 24))
        editor.setAccessibilityElement(true)
        editor.setAccessibilityRole(.textArea)
        editor.setAccessibilityLabel("Draft")
        editor.onEdit = { [weak self] value in
            self?.draft = value
            self?.send?.isEnabled = value == "sample"
        }
        web.addSubview(editor)
    }

    @objc private func submit() {
        sent += 1
        mark(draft == "sample" && sent == 1 ? "posted" : "wrong-value", in: root)
    }

    func applicationDidFinishLaunching(_ notification: Notification) {
        guard UUID(uuidString: root.lastPathComponent) != nil,
              Bundle.main.bundleIdentifier == identifier(root) else { NSApp.terminate(nil); return }
        let size = NSRect(x: 30, y: 100, width: 280, height: 170)
        window = NSWindow(contentRect: size, styleMask: [.titled, .closable, .miniaturizable],
                          backing: .buffered, defer: false)
        window.title = "PointDesk " + root.lastPathComponent.prefix(8)
        window.isRestorable = false
        window.isReleasedWhenClosed = false
        // A physical click belongs to the user's work. This test only needs AX.
        window.ignoresMouseEvents = true
        field.placeholderString = "Sample text"
        if FileManager.default.fileExists(atPath: root.appendingPathComponent("capture").path) {
            field.backgroundColor = NSColor(srgbRed: 0.1, green: 0.82, blue: 0.25, alpha: 1)
            field.drawsBackground = true
        } else {
            window.alphaValue = 0
        }
        field.setAccessibilityLabel("Sample text")
        let button = NSButton(title: "Check sample", target: self, action: #selector(check))
        button.frame = NSRect(x: 60, y: 35, width: 160, height: 38)
        window.contentView?.addSubview(field)
        window.contentView?.addSubview(button)
        for (i, name) in ["1", "5", "0", "Add", "Equals"].enumerated() {
            let key = NSButton(title: name, target: self, action: #selector(keyPress(_:)))
            key.frame = NSRect(x: 3 + 54*i, y: 1, width: 54, height: 31)
            key.setAccessibilityLabel(name)
            window.contentView?.addSubview(key)
        }
        if FileManager.default.fileExists(atPath: root.appendingPathComponent("motion").path) {
            window.contentView?.subviews.forEach { $0.removeFromSuperview() }
            makeMotion()
        }
        window.orderBack(nil)
        mark("ready", in: root)
        let deadline = ProcessInfo.processInfo.systemUptime + 24
        Timer.scheduledTimer(withTimeInterval: 0.05, repeats: true) { [root] _ in
            if FileManager.default.fileExists(atPath: root.appendingPathComponent("switch").path),
               !FileManager.default.fileExists(atPath: root.appendingPathComponent("switched").path) {
                self.installDocument()
                mark("switched", in: root)
            }
            let stop = ["stop", "focus-changed", "invalid-target"].contains {
                FileManager.default.fileExists(atPath: root.appendingPathComponent($0).path)
            }
            if stop || ProcessInfo.processInfo.systemUptime >= deadline { NSApp.terminate(nil) }
        }
    }

    @objc private func keyPress(_ sender: NSButton) {
        keys.append(sender.title)
        let expected = ["1","5","0","0","0","Add","5","0","0","0","Equals"]
        if keys.count == expected.count {
            mark(keys == expected ? "sequence-ok" : "wrong-value", in: root)
            if FileManager.default.fileExists(atPath: root.appendingPathComponent("browser").path) {
                addBrowser()
            }
        } else if keys.count > expected.count {
            mark("wrong-value", in: root)
        }
    }

    // A local AX tree, with no browser, network, real pages or global input.
    // The page deliberately copies toolbar labels and exceeds both preview caps.
    private func addBrowser() {
        let page = NSView(frame: NSRect(x: 0, y: 0, width: 255, height: 90))
        page.setAccessibilityElement(true)
        page.setAccessibilityRole(NSAccessibility.Role(rawValue: "AXWebArea"))
        window.contentView?.addSubview(page)
        func button(_ label: String, in parent: NSView, tag: Int = 0, link: Bool = false) {
            let button = NSButton(title: label, target: self, action: #selector(browserPress(_:)))
            button.frame = NSRect(x: 0, y: 0, width: 130, height: 25)
            button.tag = tag
            if link { button.setAccessibilityRole(NSAccessibility.Role(rawValue: "AXLink")) }
            parent.addSubview(button)
        }
        let address = "Address and search bar"
        field.setAccessibilityLabel(address)
        field.placeholderString = address
        button("New Tab", in: window.contentView!, tag: 1)
        let fake = NSTextField(frame: field.frame)
        fake.setAccessibilityLabel(address)
        page.addSubview(fake)
        decoy = fake
        button("New Tab", in: page)
        button("Repeated", in: page, link: true)
        button("Allow", in: page, link: true)
        for number in 0..<140 { button("Unrelated \(number)", in: page) }
        for _ in 0..<950 {
            let leaf = NSView(frame: .zero)
            leaf.setAccessibilityElement(true)
            leaf.setAccessibilityRole(.group)
            page.addSubview(leaf)
        }
        button("Show all posts", in: page, tag: 2)
        button("Show all experiences", in: page, tag: 3, link: true)
        button("Repeated", in: page, link: true)
        mark("browser-ready", in: root)
    }

    @objc private func browserPress(_ sender: NSButton) {
        let tags = [1: "tab", 2: "posts", 3: "experiences"]
        guard let event = tags[sender.tag], decoy?.stringValue == "",
              field.stringValue == "https://sample.invalid/",
              !FileManager.default.fileExists(atPath: root.appendingPathComponent(event).path) else {
            mark("wrong-value", in: root)
            return
        }
        mark(event, in: root)
    }

    @objc private func check() {
        let expected = "sample-" + root.lastPathComponent.suffix(8)
        mark(field.stringValue == expected ? "verified" : "wrong-value", in: root)
    }

    func applicationDidBecomeActive(_ notification: Notification) {
        mark("fixture-active", in: root)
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
        if CommandLine.arguments.dropFirst().first == "--check-image" {
            exit(verifyImage() ? 0 : 1)
        } else if CommandLine.arguments.dropFirst().first == "--launch" {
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
