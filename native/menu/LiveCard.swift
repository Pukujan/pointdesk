import AppKit

@MainActor
final class LiveCard: NSPanel {
    var submit: ((String) -> Void)?
    var endLive: (() -> Void)?
    var control: (() -> Void)?
    private let mode = NSTextField(labelWithString: "")
    private let question = NSTextField(wrappingLabelWithString: "")
    private let response = NSTextField(wrappingLabelWithString: "")
    private let scroll = NSScrollView()
    private let input = NSTextField()
    private let skipButton = NSButton(title: "Skip voice", target: nil, action: nil)
    private let endButton = NSButton(title: "End Live", target: nil, action: nil)
    private let accent = NSColor(srgbRed: 1.0, green: 0.764, blue: 0.55, alpha: 1)
    private var height: CGFloat = 136

    override var canBecomeKey: Bool { true }
    override var canBecomeMain: Bool { false }

    init() {
        super.init(contentRect: NSRect(x: 0, y: 0, width: 332, height: 136),
                   styleMask: [.borderless, .nonactivatingPanel], backing: .buffered, defer: false)
        title = "PointDesk Live"
        isReleasedWhenClosed = false
        backgroundColor = .clear
        isOpaque = false
        hasShadow = true
        hidesOnDeactivate = false
        animationBehavior = .none
        becomesKeyOnlyIfNeeded = true
        level = .statusBar
        collectionBehavior = [.canJoinAllSpaces, .canJoinAllApplications, .fullScreenAuxiliary, .ignoresCycle]
        appearance = NSAppearance(named: .darkAqua)
        let root = NSView(frame: NSRect(origin: .zero, size: frame.size))
        root.wantsLayer = true
        root.layer?.backgroundColor = NSColor(srgbRed: 0.13, green: 0.082, blue: 0.16, alpha: 0.98).cgColor
        root.layer?.cornerRadius = 19
        root.layer?.borderWidth = 1
        root.layer?.borderColor = NSColor.white.withAlphaComponent(0.22).cgColor
        contentView = root
        for element in [mode, question, scroll, input, skipButton, endButton] { root.addSubview(element) }
        scroll.drawsBackground = false
        scroll.hasVerticalScroller = true
        scroll.scrollerStyle = .overlay
        scroll.autohidesScrollers = true
        scroll.documentView = response
        response.isSelectable = true
        mode.font = .systemFont(ofSize: 12.5, weight: .semibold)
        mode.textColor = accent
        question.textColor = NSColor(white: 0.75, alpha: 1)
        question.font = .systemFont(ofSize: 12)
        response.textColor = .white
        response.font = .systemFont(ofSize: 14, weight: .medium)
        for label in [question, response] {
            label.preferredMaxLayoutWidth = 300
            label.lineBreakMode = .byWordWrapping
        }
        for button in [endButton, skipButton] {
            button.target = self
            button.isBordered = false
            button.font = .systemFont(ofSize: 12, weight: .medium)
            button.focusRingType = .none
        }
        endButton.contentTintColor = NSColor(srgbRed: 1, green: 0.65, blue: 0.61, alpha: 1)
        endButton.action = #selector(stop)
        skipButton.action = #selector(silence)
        input.target = self
        input.action = #selector(entered)
        input.placeholderString = "Type a request and press Return"
        input.setAccessibilityLabel("Live request")
        input.bezelStyle = .roundedBezel
        input.font = .systemFont(ofSize: 13)
        input.focusRingType = .none
        input.frame = NSRect(x: 12, y: 12, width: 308, height: 26)
        initialFirstResponder = input
    }

    func reset() {
        input.stringValue = ""
        question.stringValue = ""
        response.stringValue = ""
        response.toolTip = nil
        orderOut(nil)
    }

    @objc private func stop() { endLive?() }
    @objc private func silence() { control?() }
    @objc private func entered() {
        let text = input.stringValue.trimmingCharacters(in: .whitespacesAndNewlines)
        guard !text.isEmpty else { return }
        input.stringValue = ""
        resignKey()
        submit?(text)
    }

    func display(_ live: LiveSession, near panel: NSPanel) {
        if !live.active && live.notice.isEmpty { reset(); return }
        mode.stringValue = live.active ? "Live  ·  " + (live.status == "Live" ? "Text" : live.status) : "On Demand"
        mode.toolTip = live.micOn ? "Microphone connected" : "Microphone off"
        skipButton.title = live.quick ? "Stop" : "Skip voice"
        skipButton.isHidden = live.quick ? !live.busy : !live.speaking
        if live.quick {
            skipButton.isEnabled = true
            skipButton.contentTintColor = .white
            mode.stringValue = live.usesPlan ? "Using ChatGPT plan" : "Live  ·  " + live.status
            mode.toolTip = live.modelName + " · " + live.status
        }
        else { skipButton.isEnabled = true; skipButton.contentTintColor = nil }
        endButton.title = live.active ? "End Live" : "Dismiss"
        input.isEnabled = live.accepting
        input.isHidden = !live.active
        question.stringValue = live.heard
        question.toolTip = live.heard
        var body = live.reply
        if live.working && body.isEmpty { body = live.coding }
        if !live.notice.isEmpty { body = live.notice }
        if body.isEmpty {
            if live.status == "Starting" { body = live.quick ? "Connecting…" : "Loading LFM3 on this Mac…" }
            else if live.status == "Starting mic" { body = "Checking microphone access…" }
            else if live.quick && live.heard.isEmpty { body = live.micOn ? "Say what you’d like to do." : "Type a request below." }
            else if !live.heard.isEmpty { body = "…" }
            else { body = live.micOn ? "Point and ask “What’s this?”" : "Ask about the screen under your pointer." }
        }
        let previous = response.stringValue
        let changed = body != previous
        let atEnd = scroll.documentVisibleRect.maxY >= response.frame.height - 2
        if changed { response.stringValue = body }
        response.toolTip = body
        func measure(_ label: NSTextField, _ cap: CGFloat) -> CGFloat {
            if label.stringValue.isEmpty { return 0 }
            let fitting = label.cell?.cellSize(forBounds: NSRect(x: 0, y: 0, width: 300, height: CGFloat.greatestFiniteMagnitude))
            return min(cap, ceil(fitting?.height ?? 22) + 2)
        }
        let q = measure(question, 34)
        let full = max(22, measure(response, .greatestFiniteMagnitude))
        let a = min(180, full)
        let bottom: CGFloat = live.active ? 48 : 14
        height = bottom + a + (q == 0 ? 0 : q + 6) + 42
        align(to: panel)
        mode.frame = NSRect(x: 16, y: height-31, width: 150, height: 20)
        endButton.frame = NSRect(x: 252, y: height-35, width: 70, height: 27)
        skipButton.frame = NSRect(x: 168, y: height-35, width: 82, height: 27)
        question.frame = NSRect(x: 14, y: bottom+a+6, width: 300, height: q)
        scroll.frame = NSRect(x: 14, y: bottom, width: 304, height: a)
        response.frame = NSRect(x: 0, y: 0, width: 300, height: full)
        if changed && (!body.hasPrefix(previous) || atEnd) {
            let follow = body.hasPrefix(previous) && !previous.isEmpty
            response.scroll(NSPoint(x:0, y:follow ? full-a : 0))
        }
        if panel.isVisible && !isVisible { orderFrontRegardless() }
    }

    func align(to panel: NSPanel) {
        let anchor = panel.frame
        guard let screen = panel.screen ?? NSScreen.main else { return }
        let visible = screen.visibleFrame
        let x = max(visible.minX, min(visible.maxX - 332, anchor.midX - 166))
        let y = anchor.maxY + 8 + height < visible.maxY ? anchor.maxY + 8 : anchor.minY - height - 8
        setFrame(NSRect(x: x, y: max(visible.minY, y), width: 332, height: height), display: true)
    }
}
