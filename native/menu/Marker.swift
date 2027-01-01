import AppKit

// Desktop points use AppKit's lower-left origin, including on displays with
// negative origins. A single stroke can therefore cross a display boundary.
struct MarkerTrail {
    private struct Segment {
        let start, control, end: CGPoint
        let born, duration: TimeInterval
        var bounds: CGRect {
            CGRect(origin: start, size: .zero).union(CGRect(origin: control, size: .zero))
                .union(CGRect(origin: end, size: .zero)).insetBy(dx: -5, dy: -5)
        }
    }

    private var segments: [Segment] = []
    private var drawing = false
    var hasTip: Bool { drawing }
    var isEmpty: Bool { segments.isEmpty }
    var bounds: CGRect { segments.reduce(.null) { $0.union($1.bounds) } }

    static func opacity(age: TimeInterval, duration: TimeInterval) -> CGFloat {
        let fraction = max(0, min(1, age / duration))
        // Slow at first so recent markings stay legible, then ease out to zero.
        let t = fraction * fraction
        return (1 - t) * (1 - t) * (1 + 2 * t)
    }

    mutating func begin(_ point: CGPoint, at now: TimeInterval, duration: TimeInterval) {
        drawing = true
        segments.append(Segment(start: point, control: point, end: point, born: now, duration: duration))
    }

    // Round each sample with a quadratic between consecutive midpoints. Only
    // the newest tip changes. Earlier segments retain their individual clocks.
    mutating func extend(_ point: CGPoint, at now: TimeInterval, duration: TimeInterval) -> CGRect {
        guard drawing, let tip = segments.last else { return .null }
        if now >= tip.born + tip.duration {
            begin(point, at: now, duration: duration)
            return segments.last!.bounds
        }
        guard hypot(point.x - tip.end.x, point.y - tip.end.y) >= 0.35 else { return .null }
        let mid = CGPoint(x: (tip.end.x + point.x) / 2, y: (tip.end.y + point.y) / 2)
        let curve = Segment(start: tip.start, control: tip.end, end: mid, born: tip.born, duration: tip.duration)
        let next = Segment(start: mid, control: mid, end: point, born: now, duration: duration)
        segments[segments.count - 1] = curve
        segments.append(next)
        return tip.bounds.union(curve.bounds).union(next.bounds)
    }

    mutating func end() { drawing = false }

    mutating func expire(at now: TimeInterval) {
        // Duration can change between strokes, so expiry order is not FIFO.
        if let tip = segments.last, now >= tip.born + tip.duration { drawing = false }
        segments.removeAll { now >= $0.born + $0.duration }
    }

    func draw(in context: CGContext, clip: CGRect, at now: TimeInterval) {
        context.saveGState()
        defer { context.restoreGState() }
        context.clip(to: clip)
        context.setShouldAntialias(true)
        context.setLineCap(.round)
        context.setLineJoin(.round)
        // On the clear canvas, replacing alpha prevents a row of darker beads
        // where round caps overlap during the fade. Draw all outlines first.
        context.setBlendMode(.copy)
        let visible = segments.filter { $0.bounds.intersects(clip) }
        for (width, color) in Self.pens {
            context.setStrokeColor(color)
            context.setFillColor(color)
            context.setLineWidth(width)
            var alpha = -1
            var previous: CGPoint?
            for segment in visible {
                let opacity = Self.opacity(age: now - segment.born, duration: segment.duration)
                guard opacity > 0 else { continue }
                let amount = max(1, Int((opacity * 255).rounded()))
                if amount != alpha {
                    if previous != nil { context.strokePath() }
                    previous = nil
                    alpha = amount
                    context.setAlpha(CGFloat(amount) / 255)
                }
                if segment.start == segment.control && segment.control == segment.end {
                    if previous != nil { context.strokePath() }
                    previous = nil
                    context.fillEllipse(in: CGRect(origin: segment.end, size: .zero)
                        .insetBy(dx: -width / 2, dy: -width / 2))
                } else {
                    if previous != segment.start { context.move(to: segment.start) }
                    context.addQuadCurve(to: segment.end, control: segment.control)
                    previous = segment.end
                }
            }
            if previous != nil { context.strokePath() }
        }
    }

    // Midnight edge remains distinct on white, cyan core carries on dark UI.
    private static let pens: [(CGFloat, CGColor)] = [
        (6.8, CGColor(red: 0.015, green: 0.105, blue: 0.21, alpha: 1)),
        (4.2, CGColor(red: 0.03, green: 0.95, blue: 1, alpha: 1))
    ]
}

@MainActor
final class MarkerPanel: NSPanel {
    override var canBecomeKey: Bool { false }
    override var canBecomeMain: Bool { false }
    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }

    init(frame: CGRect, marker: Marker) {
        super.init(contentRect: frame, styleMask: [.borderless, .nonactivatingPanel],
                   backing: .buffered, defer: false)
        setFrame(frame, display: false)
        isReleasedWhenClosed = false
        isOpaque = false
        backgroundColor = .clear
        hasShadow = false
        hidesOnDeactivate = false
        ignoresMouseEvents = true
        isMovable = false
        isExcludedFromWindowsMenu = true
        animationBehavior = .none
        // Stay below the menu bar so the user's exit control remains reachable.
        level = NSWindow.Level(rawValue: NSWindow.Level.mainMenu.rawValue - 1)
        collectionBehavior = [.canJoinAllSpaces, .canJoinAllApplications, .fullScreenAuxiliary,
                              .stationary, .ignoresCycle]
        let canvas = MarkerCanvas(frame: CGRect(origin: .zero, size: frame.size))
        canvas.marker = marker
        canvas.wantsLayer = true
        contentView = canvas
    }

    func intercept(_ enabled: Bool) {
        // Window Server can hit-test through completely transparent pixels.
        // Give the empty canvas one alpha step only while drawing.
        backgroundColor = enabled ? NSColor(white: 0, alpha: 1.0 / 255) : .clear
        title = enabled ? "PointDesk Drawing" : "PointDesk Fading Ink"
        ignoresMouseEvents = !enabled
        acceptsMouseMovedEvents = enabled
        if let view = contentView { invalidateCursorRects(for: view) }
    }
}

@MainActor
private final class MarkerCanvas: NSView {
    weak var marker: Marker?
    override var isOpaque: Bool { false }
    override var mouseDownCanMoveWindow: Bool { false }
    override func acceptsFirstMouse(for event: NSEvent?) -> Bool { true }

    override func resetCursorRects() {
        if marker?.drawing == true { addCursorRect(bounds, cursor: .crosshair) }
    }

    override func mouseMoved(with event: NSEvent) {
        if marker?.drawing == true { NSCursor.crosshair.set() }
    }

    override func mouseDown(with event: NSEvent) {
        if let window = window { marker?.begin(window.convertPoint(toScreen: event.locationInWindow)) }
    }

    override func mouseDragged(with event: NSEvent) {
        if let window = window { marker?.extend(window.convertPoint(toScreen: event.locationInWindow)) }
    }

    override func mouseUp(with event: NSEvent) {
        mouseDragged(with: event)
        marker?.end()
    }

    override func rightMouseDown(with event: NSEvent) {
        marker?.exitDrawing()
    }

    override func draw(_ dirtyRect: NSRect) {
        guard let context = NSGraphicsContext.current?.cgContext, let window = window else { return }
        context.clear(dirtyRect)
        let origin = window.frame.origin
        context.saveGState()
        context.translateBy(x: -origin.x, y: -origin.y)
        marker?.trail.draw(in: context, clip: dirtyRect.offsetBy(dx: origin.x, dy: origin.y),
                           at: ProcessInfo.processInfo.systemUptime)
        context.restoreGState()
    }
}

@MainActor
final class Marker: NSObject {
    var duration: TimeInterval = 10 {
        didSet { if ![10.0, 15.0, 20.0].contains(duration) { duration = 10 } }
    }
    var onExit: (() -> Void)?
    var onPenUp: ((MarkerTrail, TimeInterval) -> Void)?
    var hasInk: Bool { !trail.isEmpty }
    fileprivate private(set) var drawing = false
    fileprivate private(set) var trail = MarkerTrail()
    private var panels: [MarkerPanel] = []
    private var timer: Timer?
    private var now: TimeInterval { ProcessInfo.processInfo.systemUptime }

    override init() {
        super.init()
        NotificationCenter.default.addObserver(self, selector: #selector(screensChanged(_:)),
                                               name: NSApplication.didChangeScreenParametersNotification,
                                               object: nil)
    }

    func setDrawing(_ enabled: Bool) {
        guard enabled != drawing else { return }
        drawing = enabled
        if enabled {
            if panels.isEmpty { showPanels() }
            NSCursor.crosshair.set()
        } else {
            trail.end()
            NSCursor.arrow.set()
        }
        for panel in panels { panel.intercept(enabled) }
        if !drawing && !hasInk { hidePanels() }
    }

    func clear() {
        let dirty = trail.bounds
        trail = MarkerTrail()
        invalidate(dirty)
        stopTimer()
    }

    fileprivate func exitDrawing() {
        guard drawing else { return }
        setDrawing(false)
        onExit?()
    }

    fileprivate func begin(_ point: CGPoint) {
        guard drawing else { return }
        trail.begin(point, at: now, duration: duration)
        invalidate(CGRect(origin: point, size: .zero).insetBy(dx: -5, dy: -5))
        guard timer == nil else { return }
        let timer = Timer(timeInterval: 1.0 / 30, target: self, selector: #selector(tick(_:)), userInfo: nil,
                          repeats: true)
        self.timer = timer
        RunLoop.main.add(timer, forMode: .common)
    }

    fileprivate func extend(_ point: CGPoint) {
        guard drawing else { return }
        // If the user held still until the entire tip faded, start a new line.
        guard trail.hasTip else { begin(point); return }
        let dirty = trail.extend(point, at: now, duration: duration)
        invalidate(dirty)
    }

    fileprivate func end() {
        guard trail.hasTip else { return }
        trail.end()
        if hasInk { onPenUp?(trail, now) }
    }

    @objc private func tick(_ timer: Timer) {
        let dirty = trail.bounds
        trail.expire(at: now)
        invalidate(dirty)
        if !hasInk { stopTimer() }
    }

    private func invalidate(_ dirty: CGRect) {
        guard !dirty.isNull else { return }
        for panel in panels where panel.frame.intersects(dirty) {
            panel.contentView?.setNeedsDisplay(panel.convertFromScreen(dirty.intersection(panel.frame)))
        }
    }

    private func stopTimer() {
        timer?.invalidate()
        timer = nil
        if !drawing { hidePanels() }
    }

    private func showPanels() {
        panels = NSScreen.screens.map { MarkerPanel(frame: $0.frame, marker: self) }
        for panel in panels {
            panel.intercept(drawing)
            panel.orderFrontRegardless()
        }
    }

    private func hidePanels() {
        for panel in panels {
            panel.ignoresMouseEvents = true
            panel.orderOut(nil)
        }
        panels.removeAll()
    }

    @objc private func screensChanged(_ notification: Notification) {
        guard drawing || hasInk else { return }
        trail.end()
        hidePanels()
        showPanels()
    }
}
