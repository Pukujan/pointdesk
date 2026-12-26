import AppKit

private let ink = NSColor(srgbRed: 0.066, green: 0.099, blue: 0.132, alpha: 1)
private let cyan = NSColor(srgbRed: 0.19, green: 0.92, blue: 0.98, alpha: 1)
private let coral = NSColor(srgbRed: 1, green: 0.48, blue: 0.45, alpha: 1)
private let quiet = NSColor(white: 0.77, alpha: 1)

@MainActor
private func text(_ value: String, in rect: NSRect, color: NSColor, centered: Bool = false) {
    let attributes: [NSAttributedString.Key: Any] = [.foregroundColor: color,
        .font: NSFont.systemFont(ofSize: 12.5, weight: .semibold)]
    let size = value.size(withAttributes: attributes)
    let x = centered ? rect.midX - size.width / 2 : rect.minX
    value.draw(at: NSPoint(x: x.rounded(), y: (rect.midY - size.height / 2).rounded()), withAttributes: attributes)
}

@MainActor
private final class PillButton: NSButton {
    var fill: NSColor?
    var tint = NSColor.white
    var symbol: String?
    var caption = ""
    var invoked: (() -> Void)?
    private var hovering = false

    init(x: CGFloat, width: CGFloat, icon: String?, label: String) {
        super.init(frame: NSRect(x: x, y: 7, width: width, height: 32))
        symbol = icon
        title = ""
        isBordered = false
        setButtonType(.momentaryChange)
        focusRingType = .none
        target = self
        action = #selector(pressed)
        hint(label)
    }
    required init?(coder: NSCoder) { fatalError() }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override var mouseDownCanMoveWindow: Bool { false }
    @objc private func pressed() { invoked?() }

    func hint(_ value: String) {
        toolTip = value
        setAccessibilityLabel(value)
        needsDisplay = true
    }
    override func updateTrackingAreas() {
        super.updateTrackingAreas()
        for area in trackingAreas where area.owner === self { removeTrackingArea(area) }
        addTrackingArea(NSTrackingArea(rect: .zero, options: [.mouseEnteredAndExited, .activeAlways, .inVisibleRect],
                                       owner: self, userInfo: nil))
    }
    override func mouseEntered(with event: NSEvent) { hovering = true; needsDisplay = true }
    override func mouseExited(with event: NSEvent) { hovering = false; needsDisplay = true }
    override func resetCursorRects() { addCursorRect(bounds, cursor: .pointingHand) }

    override func draw(_ dirtyRect: NSRect) {
        let path = NSBezierPath(roundedRect: bounds, xRadius: 16, yRadius: 16)
        if let fill { fill.setFill(); path.fill() }
        if hovering || isHighlighted {
            NSColor.white.withAlphaComponent(isHighlighted ? 0.24 : 0.11).setFill()
            path.fill()
        }
        if let symbol, let image = NSImage(systemSymbolName: symbol, accessibilityDescription: nil)?
            .withSymbolConfiguration(.init(pointSize: symbol == "xmark" ? 12 : 15, weight: .semibold)
                                       .applying(.init(paletteColors: [tint]))) {
            let center = NSPoint(x: bounds.midX - image.size.width / 2, y: bounds.midY - image.size.height / 2)
            image.draw(in: NSRect(origin: center, size: image.size), from: .zero, operation: .sourceOver,
                       fraction: 1, respectFlipped: true, hints: nil)
        } else if !caption.isEmpty {
            let start = caption == "Start"
            let mark = NSRect(x: 13, y: 12, width: 8, height: 8)
            tint.setFill()
            if start {
                let shape = NSBezierPath()
                shape.move(to: .init(x: 13, y: 11))
                shape.line(to: .init(x: 22, y: 16))
                shape.line(to: .init(x: 13, y: 21))
                shape.close()
                shape.fill()
            } else {
                NSBezierPath(roundedRect: mark, xRadius: 2, yRadius: 2).fill()
            }
            text(caption, in: bounds.offsetBy(dx: 7, dy: 0), color: tint, centered: true)
        }
    }
}

@MainActor
final class Pill: NSView {
    static let size = NSSize(width: 298, height: 46)
    private let power = PillButton(x: 114, width: 70, icon: nil, label: "Stop agent access")
    private let pen = PillButton(x: 191, width: 32, icon: "pencil", label: "Draw")
    private let more = PillButton(x: 225, width: 32, icon: "ellipsis", label: "PointDesk options")
    private let hide = PillButton(x: 259, width: 32, icon: "xmark", label: "Hide controls")
    private var caption = ""
    private var dot = cyan
    var onPower: (() -> Void)?
    var onPen: (() -> Void)?
    var onOptions: (() -> Void)?
    var onHide: (() -> Void)?

    init() {
        super.init(frame: NSRect(origin: .zero, size: Self.size))
        for button in [power, pen, more, hide] { addSubview(button) }
        power.invoked = { [weak self] in self?.onPower?() }
        pen.invoked = { [weak self] in self?.onPen?() }
        more.invoked = { [weak self] in self?.onOptions?() }
        hide.invoked = { [weak self] in self?.onHide?() }
        hide.tint = quiet
    }
    required init?(coder: NSCoder) { fatalError() }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }
    override func mouseDown(with event: NSEvent) { window?.performDrag(with: event) }
    override func resetCursorRects() { addCursorRect(NSRect(x: 0, y: 0, width: 106, height: 46), cursor: .openHand) }

    func update(_ state: AccessState, drawing: Bool, duration: Int, error: String? = nil) {
        caption = error ?? state.caption
        dot = error != nil ? coral : !state.enabled ? quiet : !state.recent.isEmpty ? .systemYellow : cyan
        toolTip = state.detail + " · Drag to move"
        setAccessibilityLabel("PointDesk, " + state.detail)
        power.caption = state.enabled ? "Stop" : "Start"
        power.fill = state.enabled ? coral.withAlphaComponent(0.17) : cyan
        power.tint = state.enabled ? NSColor(srgbRed: 1, green: 0.65, blue: 0.61, alpha: 1) : ink
        power.hint(power.caption + " agent access")
        pen.fill = drawing ? cyan : nil
        pen.tint = drawing ? ink : .white
        pen.hint(drawing ? "Finish drawing" : "Draw · \(duration) seconds")
        needsDisplay = true
    }

    override func draw(_ dirtyRect: NSRect) {
        let background = NSBezierPath(roundedRect: bounds.insetBy(dx: 0.5, dy: 0.5), xRadius: 23, yRadius: 23)
        ink.setFill()
        background.fill()
        NSColor.white.withAlphaComponent(0.23).setStroke()
        background.stroke()
        NSColor.white.withAlphaComponent(0.47).setFill()
        for x in [14, 18] {
            for y in [17, 22, 27] { NSBezierPath(ovalIn: NSRect(x: x, y: y, width: 2, height: 2)).fill() }
        }
        dot.withAlphaComponent(0.18).setFill()
        NSBezierPath(ovalIn: NSRect(x: 27, y: 16, width: 14, height: 14)).fill()
        dot.setFill()
        NSBezierPath(ovalIn: NSRect(x: 30, y: 19, width: 8, height: 8)).fill()
        text(caption, in: NSRect(x: 46, y: 0, width: 60, height: 46), color: .white)
    }
}

@MainActor
final class FloatingPanel: NSPanel {
    let pill = Pill()
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
    init() {
        super.init(contentRect: NSRect(origin: .zero, size: Pill.size), styleMask: [.borderless, .nonactivatingPanel],
                   backing: .buffered, defer: false)
        title = "PointDesk"
        isReleasedWhenClosed = false
        backgroundColor = .clear
        isOpaque = false
        hasShadow = true
        hidesOnDeactivate = false
        animationBehavior = .none
        isMovableByWindowBackground = true
        collectionBehavior = [.canJoinAllSpaces, .canJoinAllApplications, .fullScreenAuxiliary, .ignoresCycle]
        level = .statusBar
        contentView = pill
    }
    func reposition() {
        guard let screen = NSScreen.main else { return }
        let visible = screen.visibleFrame
        let saved = UserDefaults.standard.string(forKey: "pillLocation").map(NSPointFromString)
        let home = NSPoint(x: visible.maxX - Pill.size.width - 22, y: visible.minY + 26)
        let position = saved ?? home
        let rect = NSRect(origin: position, size: Pill.size)
        setFrameOrigin(NSScreen.screens.contains { $0.visibleFrame.contains(rect) } ? position : home)
    }
}
