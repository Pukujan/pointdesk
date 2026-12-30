import AppKit
import AVFoundation
import ApplicationServices
import Carbon.HIToolbox
import CryptoKit
import Foundation
import CoreGraphics
import ScreenCaptureKit
import VideoToolbox
import ImageIO
import UniformTypeIdentifiers

typealias JSON = [String: Any]

struct SnapshotError: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

struct Frame {
    let image: CGImage
    // Coordinates in pixels from the top-left corner of the returned frame.
    let point: CGPoint

    static func project(_ point: CGPoint, from rect: CGRect, to pixels: CGSize) -> CGPoint {
        CGPoint(x: (point.x - rect.minX) * pixels.width / rect.width,
                y: (point.y - rect.minY) * pixels.height / rect.height)
    }

    static func canvas(_ width: Int, _ height: Int) throws -> CGContext {
        guard let context = CGContext(data: nil, width: width, height: height,
                                      bitsPerComponent: 8, bytesPerRow: 0,
                                      space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                      bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue) else {
            throw SnapshotError("Unable to create the image buffer.")
        }
        return context
    }

    // A randomized visual challenge. No window enumeration, permission check or screen access.
    static func fixture() throws -> Frame {
        let ctx = try canvas(960, 540)
        ctx.setFillColor(red: 0.08, green: 0.11, blue: 0.18, alpha: 1)
        ctx.fill(CGRect(x: 0, y: 0, width: 960, height: 540))
        let colors: [CGColor] = [
            CGColor(red: 1, green: 0.22, blue: 0.24, alpha: 1),
            CGColor(red: 1, green: 0.8, blue: 0.06, alpha: 1),
            CGColor(red: 0.16, green: 0.82, blue: 0.38, alpha: 1),
            CGColor(red: 0.62, green: 0.35, blue: 1, alpha: 1),
            CGColor(red: 0.16, green: 0.46, blue: 1, alpha: 1),
            CGColor(red: 1, green: 0.47, blue: 0.08, alpha: 1)
        ].shuffled()
        let shapes = [0, 1, 2, 0, 1, 2].shuffled()
        for i in 0..<6 {
            let x = CGFloat(160 + (i % 3) * 320)
            let y = CGFloat(405 - (i / 3) * 270)
            let rect = CGRect(x: x - 80, y: y - 80, width: 160, height: 160)
            ctx.setFillColor(colors[i])
            switch shapes[i] {
            case 0: ctx.fillEllipse(in: rect)
            case 1: ctx.fill(rect)
            default:
                ctx.move(to: CGPoint(x: x, y: y + 92))
                ctx.addLine(to: CGPoint(x: x - 94, y: y - 75))
                ctx.addLine(to: CGPoint(x: x + 94, y: y - 75))
                ctx.closePath()
                ctx.fillPath()
            }
        }
        guard let image = ctx.makeImage() else { throw SnapshotError("Test image failed.") }
        // Model a display left of and above the primary one, with a non-1:1 pixel ratio.
        let bounds = CGRect(x: -1440, y: -210, width: 1440, height: 810)
        let location = CGPoint(x: [-1200, -720, -240].randomElement()!,
                               y: [-7.5, 397.5].randomElement()!)
        return Frame(image: image,
                     point: project(location, from: bounds, to: CGSize(width: 960, height: 540)))
    }

    func jpeg() throws -> Data {
        let ctx = try Frame.canvas(image.width, image.height)
        ctx.draw(image, in: CGRect(x: 0, y: 0, width: image.width, height: image.height))
        // Only the returned copy receives the ring. Preserve the pixels at the pointer tip.
        let x = point.x, y = CGFloat(image.height) - point.y
        let ring = CGRect(x: x - 22, y: y - 22, width: 44, height: 44)
        ctx.setStrokeColor(red: 0, green: 0.05, blue: 0.12, alpha: 0.95)
        ctx.setLineWidth(8)
        ctx.strokeEllipse(in: ring.insetBy(dx: -1, dy: -1))
        ctx.setStrokeColor(red: 0, green: 1, blue: 1, alpha: 1)
        ctx.setLineWidth(4)
        ctx.strokeEllipse(in: ring)
        let data = NSMutableData()
        guard let marked = ctx.makeImage(),
              let output = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil)
        else { throw SnapshotError("JPEG encoder unavailable.") }
        CGImageDestinationAddImage(output, marked, [kCGImageDestinationLossyCompressionQuality: 0.88] as CFDictionary)
        guard CGImageDestinationFinalize(output) else { throw SnapshotError("JPEG encoding failed.") }
        return data as Data
    }
}

struct Request: Decodable {
    let op: String
    let app, target, display, action, button, key, text, window, label: String?
    let width, height, x, y, lines, count: Int?
    let background, captureProgress: Bool?
    let role: String?
    let scope: ControlScope?
    let pageGuard: String?
    let current, stayMinimized: Bool?

    func plainText() throws -> String {
        guard let text = text, (1...512).contains(text.utf16.count),
              !text.unicodeScalars.contains(where: {
                  [.control, .surrogate, .lineSeparator, .paragraphSeparator].contains($0.properties.generalCategory)
              }) else {
            throw SnapshotError("Expected 1 to 512 plain UTF-16 units without control characters.")
        }
        return text
    }
}

struct Display {
    let id: CGDirectDisplayID
    let bounds: CGRect

    init(at point: CGPoint) throws {
        var id: CGDirectDisplayID = 0
        var count: UInt32 = 0
        guard CGGetDisplaysWithPoint(point, 1, &id, &count) == .success, count == 1 else {
            throw SnapshotError("No active display under the pointer.")
        }
        self.id = id
        bounds = CGDisplayBounds(id)
    }

    func identifier(width: Int, height: Int) -> String {
        let mode = CGDisplayCopyDisplayMode(id)
        let rotation = CGDisplayRotation(id)
        return "\(id):\(bounds):\(rotation):\(mode?.pixelWidth ?? 0)x\(mode?.pixelHeight ?? 0):\(width)x\(height)"
    }

    static func pointer() throws -> CGPoint {
        guard let point = CGEvent(source: nil)?.location else {
            throw SnapshotError("Pointer location unavailable.")
        }
        return point
    }
}

// Foreground snapshots carry geometry and Window Server IDs, never titles.
struct Window {
    let pid: pid_t
    let number: CGWindowID
    let bounds: CGRect
    let layer: Int
    var identifier: String { "\(pid):\(number):\(bounds)" }

    static func list(includeHidden: Bool = false) -> [Window] {
        var options: CGWindowListOption = [.excludeDesktopElements]
        if !includeHidden { options.insert(.optionOnScreenOnly) }
        let list = CGWindowListCopyWindowInfo(options, kCGNullWindowID) as? [JSON] ?? []
        return list.compactMap { info in
            guard let pid = info[kCGWindowOwnerPID as String] as? pid_t,
                  let number = info[kCGWindowNumber as String] as? CGWindowID,
                  let layer = info[kCGWindowLayer as String] as? Int,
                  let raw = info[kCGWindowBounds as String] as? JSON,
                  let bounds = CGRect(dictionaryRepresentation: raw as CFDictionary),
                  !bounds.isEmpty else { return nil }
            // Only our own non-interactive ink passes clicks to the window below.
            // The pen's active canvas and floating controls still intercept clicks.
            if layer == NSWindow.Level.mainMenu.rawValue - 1,
               info[kCGWindowName as String] as? String == "PointDesk Fading Ink",
               NSRunningApplication(processIdentifier: pid)?.bundleIdentifier == "local.pointdesk.controls" {
                return nil
            }
            return Window(pid: pid, number: number, bounds: bounds, layer: layer)
        }
    }
}

struct Foreground {
    let app: String
    let window: Window?
    var target: String { window?.identifier ?? "unavailable" }

    @MainActor
    init(windows: [Window]) {
        let front = NSWorkspace.shared.frontmostApplication
        app = front?.bundleIdentifier ?? "unknown"
        window = front?.activationPolicy == .regular
            ? windows.first { $0.layer == 0 && $0.pid == front?.processIdentifier }
            : nil
    }
}

// The screenshot RPC can lose its ReplayKit connection without ever calling
// its completion handler. Ask ScreenCaptureKit for one complete video frame
// instead. No recorder, audio, pending frame reuse or second capture attempt.
private final class SingleFrame: NSObject, SCStreamOutput, SCStreamDelegate {
    private let output = AsyncThrowingStream<CGImage, Error>.makeStream(bufferingPolicy: .bufferingOldest(1))
    private let queue = DispatchQueue(label: "local.pointdesk.snapshot", qos: .userInitiated)
    private var settled = false // accessed only by the serial sample queue

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        output.continuation.finish(throwing: error)
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer,
                of type: SCStreamOutputType) {
        guard !settled, type == .screen, sample.isValid,
              let metadata = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                as? [[SCStreamFrameInfo: Any]],
              let raw = metadata.first?[.status] as? Int, let status = SCFrameStatus(rawValue: raw),
              status != .idle, status != .started else { return }
        settled = true
        var image: CGImage?
        guard status == .complete, let buffer = sample.imageBuffer,
              VTCreateCGImageFromCVPixelBuffer(buffer, options: nil, imageOut: &image) == noErr,
              let image else {
            output.continuation.finish(throwing: SnapshotError("No complete frame was available."))
            return
        }
        output.continuation.yield(image)
        output.continuation.finish()
    }

    func read(_ filter: SCContentFilter, _ config: SCStreamConfiguration) async throws -> CGImage {
        let stream = SCStream(filter: filter, configuration: config, delegate: self)
        try stream.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
        defer { try? stream.removeStreamOutput(self, type: .screen) }
        try await stream.startCapture()
        // A running stream with no complete sample should still stop even if
        // its parent MCP client has already exited.
        queue.asyncAfter(deadline: .now() + 3) { [continuation = output.continuation] in
            continuation.finish(throwing: SnapshotError("Screen capture stalled before a complete frame."))
        }
        var iterator = output.stream.makeAsyncIterator()
        let first: CGImage?
        do {
            first = try await iterator.next()
        } catch {
            try? await stream.stopCapture()
            throw error
        }
        try await stream.stopCapture()
        guard let first else { throw SnapshotError("Capture stopped before the first frame.") }
        return first
    }
}

// One dedicated stream per requested window. Hold just the latest frame,
// never composite from a screen image or record off-window pixels or audio.
private final class WindowStream: NSObject, SCStreamOutput, SCStreamDelegate {
    let id: CGWindowID
    private let queue = DispatchQueue(label: "local.pointdesk.movie")
    private var stream: SCStream?
    private var latest: CGImage?
    private var failure: SnapshotError?
    init(_ id: CGWindowID) { self.id = id }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        queue.async { self.failure = SnapshotError("Isolated window stream stopped (\((error as NSError).code)).") }
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer sample: CMSampleBuffer, of type: SCStreamOutputType) {
        guard type == .screen, sample.isValid,
              let items = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
                as? [[SCStreamFrameInfo: Any]],
              let raw = items.first?[.status] as? Int, let status = SCFrameStatus(rawValue: raw) else { return }
        if status == .idle || status == .started { return }
        var image: CGImage?
        guard status == .complete, let buffer = sample.imageBuffer,
              VTCreateCGImageFromCVPixelBuffer(buffer, options: nil, imageOut: &image) == noErr,
              let image else {
            failure = SnapshotError("Incomplete window frame (status \(raw)).")
            return
        }
        latest = image
    }

    func start(_ source: SCWindow) async throws {
        let filter = SCContentFilter(desktopIndependentWindow: source)
        let config = SCStreamConfiguration()
        config.showsCursor = false
        config.capturesAudio = false
        config.pixelFormat = kCVPixelFormatType_32BGRA
        config.queueDepth = 3
        config.minimumFrameInterval = CMTime(value: 1, timescale: 8)
        config.ignoreShadowsSingleWindow = true
        let factor = min(1, 1440 / max(source.frame.width, source.frame.height))
        config.width = max(2, Int(source.frame.width * factor))
        config.height = max(2, Int(source.frame.height * factor))
        let channel = SCStream(filter: filter, configuration: config, delegate: self)
        try channel.addStreamOutput(self, type: .screen, sampleHandlerQueue: queue)
        stream = channel
        try await channel.startCapture()
    }

    func stop() async {
        if let channel = stream {
            try? await channel.stopCapture()
            try? channel.removeStreamOutput(self, type: .screen)
            stream = nil
        }
    }

    func frame() async throws -> CGImage {
        let deadline = ProcessInfo.processInfo.systemUptime + 3
        while ProcessInfo.processInfo.systemUptime < deadline {
            let (stopped, image) = queue.sync { (failure, latest) }
            if let stopped { throw stopped }
            if let image { return image }
            try await Task.sleep(nanoseconds: 20_000_000)
        }
        throw SnapshotError("Isolated window supplied no frames.")
    }
}

extension Frame {
    func result(app: String, target: String, display: String) throws -> JSON {
        ["app": app, "target": target, "display": display,
         "width": image.width, "height": image.height,
         "x": Int(point.x), "y": Int(point.y),
         "mime": "image/jpeg", "data": try jpeg().base64EncodedString()]
    }

    @MainActor
    static func capture(progress: Bool = false) async throws -> JSON {
        func stage(_ name: String) throws {
            // Optional progress markers let the parent identify a stalled
            // capture without logging any window or image data.
            if progress {
                try FileHandle.standardOutput.write(contentsOf: Data("@\(name)\n".utf8))
            }
        }
        try stage("source")
        guard CGPreflightScreenCaptureAccess() else {
            throw SnapshotError("Screen recording access is unavailable for this process.")
        }
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        let screen = try Display(at: Display.pointer())
        guard let display = content.displays.first(where: { $0.displayID == screen.id }) else {
            throw SnapshotError("Display unavailable. Request a new snapshot.")
        }
        #if POINTDESK_FIXTURE_ONLY
        let filter = try sampleFilter(content, display: display)
        #else
        let filter = SCContentFilter(display: display, excludingWindows: [])
        #endif
        let config = SCStreamConfiguration()
        let bounds = screen.bounds
        let factor = min(CGFloat(filter.pointPixelScale), 1920 / max(bounds.width, bounds.height))
        config.width = max(1, Int((bounds.width * factor).rounded()))
        config.height = max(1, Int((bounds.height * factor).rounded()))
        #if POINTDESK_FIXTURE_ONLY
        config.showsCursor = false
        #else
        config.showsCursor = true
        #endif
        config.scalesToFit = true
        config.capturesAudio = false
        config.pixelFormat = kCVPixelFormatType_32BGRA
        config.queueDepth = 3
        config.minimumFrameInterval = CMTime(value: 1, timescale: 1)

        let front = Foreground(windows: Window.list())
        let sample = try Display.pointer()
        guard bounds.contains(sample) else {
            throw SnapshotError("Pointer changed displays. Request a new snapshot.")
        }
        try stage("frame")
        let image = try await SingleFrame().read(filter, config)
        try stage("encode")
        let current = Foreground(windows: Window.list())
        guard current.app == front.app, current.target == front.target,
              CGDisplayBounds(screen.id) == bounds else {
            throw SnapshotError("Window or display changed during capture. Request a new snapshot.")
        }
        let frame = Frame(image: image, point: project(sample, from: bounds,
                                                     to: CGSize(width: image.width, height: image.height)))
        return try frame.result(app: front.app, target: front.target,
                                display: screen.identifier(width: image.width, height: image.height))
    }
}

enum ControlScope: String, Decodable {
    case window, toolbar, web

    func includes(webArea: Bool) -> Bool {
        self == .window || (self == .web) == webArea
    }
}

private let stale = SnapshotError("The foreground window or display changed. Request a fresh snapshot.")
private let protected = SnapshotError("Could not verify the target window or control.")

// Authentication services are not user application windows. App scope for
// normal windows is chosen by the client, not inferred from titles or names.
private func userApp(_ identifier: String) -> Bool {
    switch identifier.lowercased() {
    case "", "unknown", "com.apple.securityagent", "com.apple.loginwindow",
         "com.apple.authorizationhost", "com.apple.securityuiagent", "com.apple.coreauthui",
         "com.apple.authkitui", "com.apple.tcc", "com.apple.security.authorizationhost":
        return false
    default:
        return true
    }
}

// Input is limited to ordinary foreground application windows. Fail closed when
// a target cannot be verified through both Window Server and Accessibility.
enum Input {
    static var permitted: Bool { AXIsProcessTrusted() && CGPreflightPostEventAccess() }

    static func idle() throws {
        let modifiers: CGEventFlags = [.maskCommand, .maskControl, .maskAlternate, .maskShift, .maskSecondaryFn]
        guard !IsSecureEventInputEnabled(),
              CGEventSource.flagsState(.combinedSessionState).intersection(modifiers).isEmpty,
              !(0..<32).contains(where: { index in
                  guard let button = CGMouseButton(rawValue: UInt32(index)) else { return false }
                  return CGEventSource.buttonState(.combinedSessionState, button: button)
              }) else {
            throw SnapshotError("Secure input is active or a modifier or mouse button is held.")
        }
    }

    static func attribute(_ element: AXUIElement, _ key: String) -> CFTypeRef? {
        var value: CFTypeRef?
        guard AXUIElementCopyAttributeValue(element, key as CFString, &value) == .success else { return nil }
        return value
    }

    static func element(_ root: AXUIElement, _ key: String) throws -> AXUIElement {
        guard let value = attribute(root, key), CFGetTypeID(value) == AXUIElementGetTypeID() else {
            throw protected
        }
        return value as! AXUIElement
    }

    static func label(_ element: AXUIElement) -> String? {
        for key in [kAXTitleAttribute, kAXDescriptionAttribute, kAXPlaceholderValueAttribute] {
            if let value = attribute(element, key) as? String {
                let trimmed = value.trimmingCharacters(in: .whitespacesAndNewlines)
                if !trimmed.isEmpty { return trimmed }
            }
        }
        return nil
    }

    static func protectedControl(_ element: AXUIElement, role: String) -> Bool {
        // Unknown subroles are common, but an AX communication error must not
        // silently turn a secure field into a normal text field.
        var raw: CFTypeRef?
        let status = AXUIElementCopyAttributeValue(element, kAXSubroleAttribute as CFString, &raw)
        guard [.success, .attributeUnsupported, .noValue].contains(status),
              raw as? String != kAXSecureTextFieldSubrole else { return true }
        if [kAXTextFieldRole, kAXTextAreaRole, kAXComboBoxRole].contains(role) {
            let title = label(element)?.lowercased() ?? ""
            return ["password", "passcode", "recovery key", "one-time code"].contains { title.contains($0) }
        }
        if [kAXButtonRole, kAXRadioButtonRole, kAXCheckBoxRole, "AXLink"].contains(role) {
            let title = label(element)?.lowercased() ?? ""
            return ["allow", "allow once", "always allow", "always allow this app", "allow this conversation",
                    "allow for this session", "grant access", "open system settings", "authorize"].contains(title)
        }
        return false
    }

    static func validate(_ element: AXUIElement, pid: pid_t, window: AXUIElement,
                         scope: ControlScope = .window) throws {
        var owner: pid_t = 0
        guard AXUIElementGetPid(element, &owner) == .success, owner == pid else { throw protected }
        var current = element
        var webArea = false
        for _ in 0..<40 {
            if CFEqual(current, window) {
                guard scope.includes(webArea: webArea) else { throw protected }
                return
            }
            guard let role = attribute(current, kAXRoleAttribute) as? String,
                  role != kAXSheetRole, role != kAXWindowRole,
                  !protectedControl(current, role: role) else {
                throw protected
            }
            if role == "AXWebArea" { webArea = true }
            current = try self.element(current, kAXParentAttribute)
        }
        throw protected
    }

    // The AX and Window Server APIs do not expose a shared public window ID.
    // Also check the global frame to reject another focused window of the same app.
    static func frame(_ element: AXUIElement) -> CGRect? {
        guard let xy = attribute(element, kAXPositionAttribute),
              let wh = attribute(element, kAXSizeAttribute),
              CFGetTypeID(xy) == AXValueGetTypeID(), CFGetTypeID(wh) == AXValueGetTypeID() else {
            return nil
        }
        var origin = CGPoint.zero
        var size = CGSize.zero
        guard AXValueGetValue(xy as! AXValue, .cgPoint, &origin),
              AXValueGetValue(wh as! AXValue, .cgSize, &size) else { return nil }
        return CGRect(origin: origin, size: size)
    }

    static func matches(_ frame: CGRect, _ bounds: CGRect) -> Bool {
        return bounds.insetBy(dx: -1, dy: -1).contains(frame)
            && frame.insetBy(dx: -1, dy: -1).contains(bounds)
    }

    static func ordinaryWindow(_ window: AXUIElement) -> Bool {
        guard attribute(window, kAXSubroleAttribute) as? String == kAXStandardWindowSubrole,
              attribute(window, kAXModalAttribute) as? Bool != true,
              let children = attribute(window, kAXChildrenAttribute) as? [AXUIElement] else { return false }
        return !children.contains { attribute($0, kAXRoleAttribute) as? String == kAXSheetRole }
    }

    static func verifyAX(_ window: Window, point: CGPoint?, typing: Bool) throws -> AXUIElement {
        let app = AXUIElementCreateApplication(window.pid)
        let focusedWindow = try element(app, kAXFocusedWindowAttribute)
        guard let frame = frame(focusedWindow), matches(frame, window.bounds),
              ordinaryWindow(focusedWindow) else {
            throw protected
        }
        // A pointer action targets the hit element. Keyboard focus might
        // still be in a different tab or absent altogether.
        if let point = point {
            var hit: AXUIElement?
            guard AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(point.x),
                                                    Float(point.y), &hit) == .success,
                  let hit = hit else { throw protected }
            try validate(hit, pid: window.pid, window: focusedWindow)
            return hit
        }
        let focused = try element(app, kAXFocusedUIElementAttribute)
        try validate(focused, pid: window.pid, window: focusedWindow)
        if typing {
            guard let role = attribute(focused, kAXRoleAttribute) as? String,
                  [kAXTextFieldRole, kAXTextAreaRole, kAXComboBoxRole].contains(role) else {
                throw SnapshotError("Focus an editable text field before typing.")
            }
        }
        return focused
    }

    @MainActor
    static func resolve(_ request: Request) throws -> (Window, CGPoint?) {
        guard let width = request.width, let height = request.height,
              (1...1920).contains(width), (1...1920).contains(height) else { throw stale }
        let display = try Display(at: Display.pointer())
        let windows = Window.list()
        let front = Foreground(windows: windows)
        guard display.identifier(width: width, height: height) == request.display,
              front.app == request.app, front.target == request.target,
              let window = front.window, window.bounds.intersects(display.bounds) else { throw stale }
        guard userApp(front.app) else { throw protected }
        guard request.action == "click" || request.action == "scroll" else { return (window, nil) }
        guard let x = request.x, let y = request.y, (0..<width).contains(x), (0..<height).contains(y) else {
            throw SnapshotError("Coordinates are outside the image.")
        }
        let point = CGPoint(x: display.bounds.minX + (CGFloat(x) + 0.5) * display.bounds.width / CGFloat(width),
                            y: display.bounds.minY + (CGFloat(y) + 0.5) * display.bounds.height / CGFloat(height))
        guard let hit = windows.first(where: { $0.bounds.contains(point) }),
              hit.identifier == window.identifier else {
            throw SnapshotError("The point must be inside the unobstructed foreground window.")
        }
        return (window, point)
    }

    static func post(_ events: CGEvent?..., flags: CGEventFlags = []) throws {
        guard events.allSatisfy({ $0 != nil }) else { throw SnapshotError("Could not prepare events.") }
        for event in events.compactMap({ $0 }) {
            event.flags = flags
            event.post(tap: .cghidEventTap)
        }
    }

    @MainActor
    static func perform(_ request: Request) throws -> JSON {
        guard permitted, CGPreflightScreenCaptureAccess() else {
            throw SnapshotError("Accessibility, input posting and screen recording must be available.")
        }
        try idle()
        let (window, point) = try resolve(request)
        let field = try verifyAX(window, point: point, typing: request.action == "type")
        // A busy application can take time to answer Accessibility calls.
        // Re-validate both the window and the physical controls immediately before dispatch.
        _ = try resolve(request)
        try idle()
        switch request.action {
        case "click":
            let count = request.count ?? 1
            guard let point = point, (1...2).contains(count),
                  request.button == "left" || request.button == "right" else {
                throw SnapshotError("Invalid mouse button or click count.")
            }
            let right = request.button == "right"
            let button: CGMouseButton = right ? .right : .left
            for click in 1...count {
                if click == 2 {
                    _ = try resolve(request)
                    try idle()
                }
                let down = CGEvent(mouseEventSource: nil, mouseType: right ? .rightMouseDown : .leftMouseDown,
                                   mouseCursorPosition: point, mouseButton: button)
                let up = CGEvent(mouseEventSource: nil, mouseType: right ? .rightMouseUp : .leftMouseUp,
                                 mouseCursorPosition: point, mouseButton: button)
                down?.setIntegerValueField(.mouseEventClickState, value: Int64(click))
                up?.setIntegerValueField(.mouseEventClickState, value: Int64(click))
                try post(down, up)
            }
        case "scroll":
            guard let point = point, let lines = request.lines, (-20...20).contains(lines), lines != 0 else {
                throw SnapshotError("Invalid scroll distance.")
            }
            let event = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 1,
                                wheel1: -Int32(lines), wheel2: 0, wheel3: 0)
            event?.location = point
            try post(event)
        case "key", "shortcut":
            let keys = ["enter": kVK_Return, "escape": kVK_Escape, "tab": kVK_Tab,
                        "backspace": kVK_Delete, "up": kVK_UpArrow, "down": kVK_DownArrow,
                        "left": kVK_LeftArrow, "right": kVK_RightArrow]
            let shortcuts = ["copy": kVK_ANSI_C, "paste": kVK_ANSI_V, "cut": kVK_ANSI_X,
                             "select_all": kVK_ANSI_A, "undo": kVK_ANSI_Z, "redo": kVK_ANSI_Z,
                             "find": kVK_ANSI_F, "save": kVK_ANSI_S, "new_window": kVK_ANSI_N,
                             "new_tab": kVK_ANSI_T, "close_tab": kVK_ANSI_W, "address_bar": kVK_ANSI_L,
                             "reload": kVK_ANSI_R, "zoom_in": kVK_ANSI_Equal, "zoom_out": kVK_ANSI_Minus]
            let shortcut = request.action == "shortcut"
            guard let key = request.key, let code = (shortcut ? shortcuts : keys)[key] else {
                throw SnapshotError("Unsupported key or shortcut.")
            }
            var flags: CGEventFlags = shortcut ? [.maskCommand] : []
            if key == "redo" { flags.insert(.maskShift) }
            try post(CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(code), keyDown: true),
                     CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(code), keyDown: false),
                     flags: flags)
        case "type":
            let text = try request.plainText()
            // Write the selection on the verified field, never the clipboard or global key stream.
            guard AXUIElementSetAttributeValue(field, kAXSelectedTextAttribute as CFString,
                                                text as CFString) == .success else {
                throw SnapshotError("That field does not support accessible text insertion.")
            }
        default:
            throw SnapshotError("Unsupported action.")
        }
        return ["ok": true]
    }
}

@main
enum Helper {
    @MainActor
    static func execute(_ request: Request) async throws -> JSON {
        if request.op == "window_end", let key = request.window {
            await Workspace.stopWindow(key)
            return ["ok": true]
        }
        // Older MCP processes may still invoke the updated helper on disk.
        if request.op != "test" {
            let off = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".pointdesk/disabled")
            if FileManager.default.fileExists(atPath: off.path) {
                if request.op == "status" {
                    return ["app": NSNull(), "capture": false, "control": false, "disabled": true]
                }
                throw SnapshotError("PointDesk is stopped. Use Start to enable agent access.")
            }
        }
        switch request.op {
        case "test":
            return try Frame.fixture().result(app: "pointdesk.test", target: "synthetic", display: "synthetic")
        case "status":
            return ["app": NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? "unknown",
                    "capture": CGPreflightScreenCaptureAccess(), "control": Input.permitted,
                    "accessibility": AXIsProcessTrusted(), "post_events": CGPreflightPostEventAccess()]
        case "capture":
            return try await Frame.capture(progress: request.captureProgress == true)
        case "act":
            return try Input.perform(request)
        case "workspace":
            return try await Workspace.perform(request)
        default:
            throw SnapshotError("Unknown operation.")
        }
    }

    @MainActor
    static func main() async {
        if CommandLine.arguments.count == 3, CommandLine.arguments[1] == "--encode-video" {
            do { try await MovieWriter.encode(CommandLine.arguments[2]) }
            catch { exit(1) }
            return
        }
        // Run only from a local setup command. Never reachable via an MCP tool.
        if CommandLine.arguments.dropFirst().first == "--request-accessibility" {
            let prompt = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
            let trusted = AXIsProcessTrustedWithOptions([prompt: true] as CFDictionary)
            print(trusted ? "Accessibility already granted." : "Accessibility requested. Approval is pending.")
            return
        }
        let persistent = CommandLine.arguments.dropFirst().first == "--stdio"
        repeat {
            guard let line = await Task.detached(operation: { readLine() }).value else { return }
            var result: JSON
            do {
                let request = try JSONDecoder().decode(Request.self, from: Data(line.utf8))
                result = try await execute(request)
            } catch {
                result = ["error": error.localizedDescription]
            }
            guard var output = try? JSONSerialization.data(withJSONObject: result, options: [.withoutEscapingSlashes])
            else { return }
            output.append(10)
            FileHandle.standardOutput.write(output)
        } while persistent
    }
}

// Background operations address application and window objects directly. An
// unsupported AX action never falls back to moving the pointer or sending keys.
@MainActor
enum Workspace {
    struct Entry {
        let number: CGWindowID?
        let element: AXUIElement
        let id: String
        let title: String
        let minimized: Bool
    }

    struct Control {
        let element: AXUIElement
        let label: String
        let role: String
    }

    static let unavailable = SnapshotError("No unique matching app or window. Refresh the workspace list.")
    static let refused = SnapshotError("The application did not confirm the request. Check its state before retrying.")

    static func running() -> [NSRunningApplication] {
        NSWorkspace.shared.runningApplications.filter {
            !$0.isTerminated && $0.activationPolicy == .regular && $0.bundleIdentifier != nil
        }
    }

    // Search ordinary app directories only. Never interpret the requested ID
    // as a path, URL, document name, command or launch argument.
    static func installed() -> [String: [URL]] {
        let files = FileManager.default
        let roots = [URL(fileURLWithPath: "/Applications"), URL(fileURLWithPath: "/System/Applications"),
                     files.homeDirectoryForCurrentUser.appendingPathComponent("Applications")]
        var found: [String: [URL]] = [:]
        for root in roots + roots.map({ $0.appendingPathComponent("Utilities") }) {
            guard let urls = try? files.contentsOfDirectory(at: root, includingPropertiesForKeys: nil,
                                                            options: [.skipsHiddenFiles]) else { continue }
            for url in urls.prefix(1024) where url.pathExtension.lowercased() == "app" {
                guard url.resolvingSymlinksInPath().deletingLastPathComponent().path == root.resolvingSymlinksInPath().path,
                      let bundle = Bundle(url: url), let id = bundle.bundleIdentifier, userApp(id),
                      let exe = bundle.executableURL, files.isExecutableFile(atPath: exe.path),
                      bundle.object(forInfoDictionaryKey: "LSBackgroundOnly") as? Bool != true,
                      bundle.object(forInfoDictionaryKey: "LSUIElement") as? Bool != true else { continue }
                found[id, default: []].append(url)
            }
        }
        return found
    }

    static func inventory() -> JSON {
        var apps: [String: JSON] = [:]
        let front = NSWorkspace.shared.frontmostApplication?.processIdentifier
        for process in running() {
            guard let id = process.bundleIdentifier, userApp(id) else { continue }
            apps[id] = ["app": id, "name": String((process.localizedName ?? id).prefix(200)),
                        "front": process.processIdentifier == front || apps[id]?["front"] as? Bool == true,
                        "running": true]
        }
        let installedApps = installed()
        let keys = apps.keys.sorted() + installedApps.keys.sorted().filter {
            apps[$0] == nil && installedApps[$0]?.count == 1
        }
        let list: [JSON] = keys.prefix(512).compactMap { id in
            if let running = apps[id] { return running }
            guard let url = installedApps[id]?.first else { return nil }
            return ["app": id, "name": String(url.deletingPathExtension().lastPathComponent.prefix(200)),
                    "front": false, "running": false]
        }
        return ["apps": list, "truncated": keys.count > list.count]
    }

    static func launch(_ id: String, background: Bool) async throws -> JSON {
        guard let urls = installed()[id], urls.count == 1, let url = urls.first,
              Bundle(url: url)?.bundleIdentifier == id else { throw unavailable }
        let config = NSWorkspace.OpenConfiguration()
        config.activates = !background
        config.promptsUserIfNeeded = false
        config.addsToRecentItems = false
        config.allowsRunningApplicationSubstitution = false
        do {
            let started = try await NSWorkspace.shared.openApplication(at: url, configuration: config)
            guard started.bundleIdentifier == id else { throw unavailable }
            return ["ok": true, "requested_background": background]
        } catch {
            throw SnapshotError("macOS could not open this application without additional interaction.")
        }
    }

    static func windows(_ app: NSRunningApplication) throws -> [Entry] {
        let pid = app.processIdentifier
        let root = AXUIElementCreateApplication(pid)
        guard let items = Input.attribute(root, kAXWindowsAttribute) as? [AXUIElement],
              items.count <= 128 else { throw unavailable }
        let all = CGPreflightScreenCaptureAccess()
            ? Window.list(includeHidden: true).filter { $0.pid == pid && $0.layer == 0 } : []
        let launch = app.launchDate?.timeIntervalSince1970 ?? 0
        return try items.compactMap { element in
            var owner: pid_t = 0
            guard AXUIElementGetPid(element, &owner) == .success, owner == pid else { throw protected }
            // A dialog in one window must not hide the app's other windows.
            guard Input.attribute(element, kAXSubroleAttribute) as? String == kAXStandardWindowSubrole
            else { return nil }
            let title = Input.attribute(element, kAXTitleAttribute) as? String ?? ""
            let minimized = Input.attribute(element, kAXMinimizedAttribute) as? Bool ?? false
            let bounds = Input.frame(element)
            let matches = bounds.map { frame in all.filter { Input.matches(frame, $0.bounds) } } ?? []
            // Window Server IDs survive title changes. AX-only windows have no
            // public numeric ID, so invalidate their handles on title/geometry changes.
            let identity: String
            if matches.count == 1, let match = matches.first {
                identity = "cg:\(match.number)"
            } else {
                let identifier = Input.attribute(element, kAXIdentifierAttribute) as? String ?? ""
                identity = "ax:\(identifier):\(String(describing: bounds)):\(title)"
            }
            let digest = SHA256.hash(data: Data("\(pid):\(launch):\(identity)".utf8))
            let id = digest.prefix(16).map { String(format: "%02x", $0) }.joined()
            return Entry(number: matches.count == 1 ? matches.first?.number : nil, element: element, id: id, title: String(title.prefix(512)), minimized: minimized)
        }
    }

    static func select(_ windows: [Entry], id: String?) throws -> Entry {
        let candidates = windows.filter { id == nil || $0.id == id }
        guard candidates.count == 1, let choice = candidates.first else { throw unavailable }
        guard Input.ordinaryWindow(choice.element) else { throw protected }
        return choice
    }

    static func kind(_ role: String) -> String? {
        switch role {
        case kAXButtonRole, kAXCheckBoxRole, kAXRadioButtonRole: return "button"
        case "AXLink": return "link"
        case kAXTextFieldRole, kAXTextAreaRole, kAXComboBoxRole: return "field"
        default: return nil
        }
    }

    static func control(_ element: AXUIElement, role: String) -> Control? {
        guard let kind = kind(role) else { return nil }
        if kind != "field" {
            var actions: CFArray?
            guard AXUIElementCopyActionNames(element, &actions) == .success,
                  (actions as? [String])?.contains(kAXPressAction) == true else { return nil }
        } else {
            var writable = DarwinBoolean(false)
            let value = AXUIElementIsAttributeSettable(element, kAXValueAttribute as CFString,
                                                        &writable) == .success && writable.boolValue
            guard value || (AXUIElementIsAttributeSettable(element, kAXSelectedTextAttribute as CFString,
                                                            &writable) == .success && writable.boolValue)
            else { return nil }
        }
        guard Input.attribute(element, kAXEnabledAttribute) as? Bool != false,
              !Input.protectedControl(element, role: role),
              let label = Input.label(element), label.count <= 200,
              label.rangeOfCharacter(from: .newlines) == nil else { return nil }
        return Control(element: element, label: label, role: kind)
    }

    // Read structural attributes together. A missing optional attribute is normal,
    // but a failed AX call cannot prove the rest of the scope has no duplicates.
    static func structure(_ element: AXUIElement) -> (String, String?, [AXUIElement])? {
        let keys = [kAXRoleAttribute, kAXSubroleAttribute, kAXChildrenAttribute] as CFArray
        var raw: CFArray?
        guard AXUIElementCopyMultipleAttributeValues(element, keys, [], &raw) == .success,
              let values = raw as? [AnyObject], values.count == 3, let role = values[0] as? String
        else { return nil }
        for value in values.dropFirst() where CFGetTypeID(value) == AXValueGetTypeID() {
            var error = AXError.success
            guard AXValueGetValue(value as! AXValue, .axError, &error),
                  error == .attributeUnsupported || error == .noValue else { return nil }
        }
        return (role, values[1] as? String, values[2] as? [AXUIElement] ?? [])
    }

    static func controls(_ window: Entry, pid: pid_t, scope: ControlScope = .window,
                         label: String? = nil, role requested: String? = nil) -> ([Control], Bool) {
        var queue = [(window.element, false)], next = 0
        var results: [Control] = []
        var truncated = false
        // A short, unfiltered preview and an exact look-up have different budgets.
        // The 128-result cap applies only to matches, never to unrelated controls.
        let limit = label == nil && scope == .window && requested == nil ? 1024 : 12288
        let deadline = ProcessInfo.processInfo.systemUptime + 5
        while next < queue.count {
            let (item, inPage) = queue[next]
            next += 1
            var owner: pid_t = 0
            guard ProcessInfo.processInfo.systemUptime < deadline,
                  AXUIElementGetPid(item, &owner) == .success, owner == pid else { return (results, true) }
            // Browser-only lookups should not request even the first group of page children.
            if scope == .toolbar, Input.attribute(item, kAXRoleAttribute) as? String == "AXWebArea" { continue }
            guard let (role, subrole, children) = structure(item) else { return (results, true) }
            let web = inPage || role == "AXWebArea"
            guard !(web && scope == .toolbar), role != kAXSheetRole, role != kAXMenuRole,
                  role != kAXWindowRole || CFEqual(item, window.element) else { continue }
            guard subrole != kAXSecureTextFieldSubrole, subrole != kAXCloseButtonSubrole,
                  subrole != kAXMinimizeButtonSubrole, subrole != kAXZoomButtonSubrole else { continue }
            if scope.includes(webArea: web), let kind = kind(role),
               requested == nil || requested == kind,
               label == nil || label == Input.label(item),
               let candidate = control(item, role: role), label == nil || candidate.label == label {
                if results.count >= 128 { return (results, true) }
                results.append(candidate)
            }
            let space = limit - queue.count
            if children.count > space {
                if label != nil { return (results, true) }
                truncated = true
            }
            queue.append(contentsOf: children.prefix(space).map { ($0, web) })
        }
        return (results, truncated)
    }

    // A helper process retains real AX references. Matching a URL or the
    // current window title alone would confuse two tabs on the same site.
    private static var recordings: [String: WindowStream] = [:]
    static func stopWindow(_ key: String) async {
        if let stream = recordings.removeValue(forKey: key) { await stream.stop() }
    }
    static var pages: [String: (String, AXUIElement, AXUIElement, String)] = [:]
    static let changed = SnapshotError("Selected window or document unavailable or changed. No fallback.")
    static func page(_ window: Entry, guardKey: String?) throws -> JSON {
        var queue = [window.element], next = 0
        var root: AXUIElement?
        let deadline = ProcessInfo.processInfo.systemUptime + 2
        while next < queue.count {
            let item = queue[next]
            next += 1
            guard next <= 2500, ProcessInfo.processInfo.systemUptime < deadline,
                  let (role, _, children) = structure(item) else { throw changed }
            if role == "AXWebArea" {
                guard root == nil else { throw changed }
                root = item
            } else {
                guard role != kAXSheetRole, children.count <= 2500 - queue.count else { throw changed }
                queue.append(contentsOf: children)
            }
        }
        guard let area = root else { throw changed }
        let raw = Input.attribute(area, kAXURLAttribute)
        guard let address = (raw as? URL)?.absoluteString ?? (raw as? String),
              let url = URL(string: address), ["http", "https"].contains(url.scheme?.lowercased()),
              url.host != nil, url.user == nil, url.password == nil else { throw changed }
        let key = guardKey ?? UUID().uuidString
        if guardKey != nil {
            guard let saved = pages[key], saved.0 == window.id, CFEqual(saved.1, window.element),
                  CFEqual(saved.2, area), saved.3 == address else { throw changed }
        } else {
            guard pages.count < 32 else { throw changed }
            pages[key] = (window.id, window.element, area, address)
        }
        return ["window": window.id, "guard": key, "url": address]
    }

    static func target(_ request: Request, app: NSRunningApplication, entries: [Entry]) async throws -> JSON {
        let selected: Entry
        if request.current == true {
            let element = try Input.element(AXUIElementCreateApplication(app.processIdentifier), kAXFocusedWindowAttribute)
            guard app.isActive, let active = entries.first(where: { CFEqual($0.element, element) }),
                  request.window == nil || request.window == active.id else { throw changed }
            selected = try select(entries, id: active.id)
        } else {
            guard request.window != nil else { throw changed }
            selected = try select(entries, id: request.window)
        }
        guard request.stayMinimized != true || selected.minimized else { throw changed }
        if request.action == "window_status" {
            guard let frame = Input.frame(selected.element) else { throw changed }
            let unique = entries.filter { entry in
                guard let other = Input.frame(entry.element) else { return true }
                return Input.matches(frame, other)
            }.count == 1
            return ["window": selected.id, "minimized": selected.minimized, "unique": unique,
                    "bounds": [frame.minX, frame.minY, frame.width, frame.height]]
        }
        if request.action == "window_frame" {
            guard CGPreflightScreenCaptureAccess(), let id = selected.number, !selected.minimized else {
                throw SnapshotError("An unambiguous, non-minimized window with existing capture access is required.")
            }
            if recordings[selected.id] == nil {
                let content = try await SCShareableContent.excludingDesktopWindows(true, onScreenWindowsOnly: false)
                let candidates = content.windows.filter {
                    $0.windowID == id && $0.windowLayer == 0 && $0.owningApplication?.processID == app.processIdentifier
                }
                guard candidates.count == 1, let source = candidates.first, !source.frame.isEmpty else { throw changed }
                #if POINTDESK_FIXTURE_ONLY
                let fixture = URL(fileURLWithPath: FileManager.default.currentDirectoryPath).lastPathComponent
                guard UUID(uuidString: fixture) != nil, app.bundleIdentifier == "org.pointdesk.installer-sample." + fixture
                else { throw changed }
                #endif
                let stream = WindowStream(id)
                try await stream.start(source)
                recordings[selected.id] = stream
            }
            guard let stream = recordings[selected.id], stream.id == id else { throw changed }
            let image = try await stream.frame()
            let again = try select(windows(app), id: selected.id)
            guard !app.isTerminated, !again.minimized, CFEqual(again.element, selected.element),
                  again.number == id else { throw changed }
            let data = NSMutableData()
            guard let dest = CGImageDestinationCreateWithData(data, UTType.jpeg.identifier as CFString, 1, nil)
            else { throw changed }
            CGImageDestinationAddImage(dest, image, [kCGImageDestinationLossyCompressionQuality: 0.8] as CFDictionary)
            guard CGImageDestinationFinalize(dest) else { throw changed }
            return ["jpeg": (data as Data).base64EncodedString()]
        }
        return try page(selected, guardKey: request.pageGuard)
    }

    // AXValue can change only an accessibility mirror in a contenteditable.
    // Replace the selection through the editor, with no global paste, focus or keystrokes.
    static func edit(_ field: AXUIElement, text: String) throws -> JSON {
        let selection = kAXSelectedTextAttribute as CFString
        var writable = DarwinBoolean(false)
        guard AXUIElementIsAttributeSettable(field, selection, &writable) == .success, writable.boolValue,
              let old = Input.attribute(field, kAXValueAttribute) as? String, old.isEmpty,
              let raw = Input.attribute(field, kAXSelectedTextRangeAttribute),
              CFGetTypeID(raw) == AXValueGetTypeID() else {
            throw SnapshotError("No verified empty background editor. No input sent.")
        }
        var existing = CFRange()
        guard AXValueGetValue(raw as! AXValue, .cfRange, &existing), existing.location == 0,
              existing.length == 0 else { throw changed }
        guard AXUIElementSetAttributeValue(field, selection, text as CFString) == .success else {
            throw SnapshotError("Editor did not confirm the change. Check the draft. Do not retry.")
        }
        Thread.sleep(forTimeInterval: 0.12)
        guard Input.attribute(field, kAXValueAttribute) as? String == text,
              let updated = Input.attribute(field, kAXSelectedTextRangeAttribute),
              CFGetTypeID(updated) == AXValueGetTypeID(),
              AXValueGetValue(updated as! AXValue, .cfRange, &existing), existing.location == text.utf16.count,
              existing.length == 0 else {
            throw SnapshotError("Draft persistence unknown. Check the page. Do not retry.")
        }
        return ["ok": true, "retained": true, "application_verified": false]
    }

    static func interact(_ request: Request, app: NSRunningApplication, window: Entry) throws -> JSON {
        let scope = request.scope ?? .window
        func verifyPage(_ entry: Entry) throws {
            guard request.stayMinimized != true || entry.minimized else { throw changed }
            if let guardKey = request.pageGuard {
                guard scope == .web else { throw changed }
                _ = try page(entry, guardKey: guardKey)
            }
        }
        try verifyPage(window)
        let role: String?
        switch request.action {
        case "controls": role = request.role
        case "press":
            role = request.role ?? "button"
            guard role == "button" || role == "link" else { throw protected }
        case "set_text":
            guard request.role == nil || request.role == "field" else { throw protected }
            role = "field"
        default: throw protected
        }
        let (items, partial) = controls(window, pid: app.processIdentifier, scope: scope,
                                        label: request.label, role: role)
        if request.action == "controls" {
            try verifyPage(window)
            var result: JSON = ["controls": items.map { ["label": $0.label, "role": $0.role] },
                                "truncated": partial, "scope": scope.rawValue]
            if partial { result["note"] = "Incomplete results. Narrow controls by exact label, role or toolbar/web scope." }
            return result
        }
        guard request.label != nil, let role else { throw protected }
        guard !partial else {
            throw SnapshotError("Incomplete accessibility scan. Cannot verify uniqueness. No input sent.")
        }
        guard let control = items.first else {
            throw SnapshotError("No enabled \(role) with this exact accessible label in \(scope.rawValue). No input sent.")
        }
        guard items.count == 1 else {
            throw SnapshotError("Multiple enabled controls match this role and label. No input sent.")
        }
        let current = try select(windows(app), id: window.id)
        guard CFEqual(window.element, current.element), !app.isTerminated,
              let currentRole = Input.attribute(control.element, kAXRoleAttribute) as? String,
              let selected = self.control(control.element, role: currentRole),
              selected.label == control.label, selected.role == role else { throw unavailable }
        try Input.validate(control.element, pid: app.processIdentifier, window: current.element, scope: scope)
        try verifyPage(current)
        let root = FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".pointdesk")
        guard !["paused", "disabled"].contains(where: {
            FileManager.default.fileExists(atPath: root.appendingPathComponent($0).path)
        }) else { throw SnapshotError("PointDesk input stopped locally.") }
        try Input.idle()
        if request.action == "press" {
            guard AXUIElementPerformAction(control.element, kAXPressAction as CFString) == .success else {
                throw refused
            }
        } else {
            let text = try request.plainText()
            if scope == .web || (scope == .window && (try? Input.validate(control.element, pid: app.processIdentifier,
                                                                  window: current.element, scope: .toolbar)) == nil) {
                return try edit(control.element, text: text)
            }
            guard AXUIElementSetAttributeValue(control.element, kAXValueAttribute as CFString,
                                               text as CFString) == .success else { throw refused }
        }
        return ["ok": true]
    }

    static func perform(_ request: Request) async throws -> JSON {
        if request.action == "list" { return inventory() }
        guard let id = request.app, id.contains("."), id.utf8.count <= 191, userApp(id),
              id.rangeOfCharacter(from: CharacterSet(charactersIn: ":/\\").union(.controlCharacters)) == nil
        else { throw protected }
        let candidates = running().filter { $0.bundleIdentifier == id }
        if request.action == "launch", candidates.isEmpty {
            try Input.idle()
            return try await launch(id, background: request.background ?? true)
        }
        // Different running instances (e.g. personal and automation profiles)
        // may share a bundle ID. Only select a process by a verified window.
        var owners = candidates
        if candidates.count > 1, AXIsProcessTrusted() {
            if request.action == "windows" {
                let all = try candidates.flatMap { try windows($0) }
                return ["windows": all.map { ["id": $0.id, "title": $0.title, "minimized": $0.minimized] as JSON }]
            }
            if request.current == true {
                owners = candidates.filter { $0.isActive }
            } else if let key = request.window, ["window_status", "page_target", "window_frame", "controls",
                                                  "press", "set_text"].contains(request.action ?? "") {
                owners = try candidates.filter { try windows($0).contains(where: { $0.id == key }) }
            }
        }
        guard owners.count == 1, let app = owners.first, !app.isTerminated else { throw unavailable }
        if request.action == "launch", request.background != false {
            return ["ok": true, "already_running": true]
        }
        // App-level requests use NSRunningApplication. They do not require
        // AX window enumeration and remain usable when no window is open.
        if request.action == "quit" || (request.action == "activate" && request.window == nil)
            || request.action == "launch" {
            try Input.idle()
            guard !app.isTerminated else { throw unavailable }
            let accepted = request.action == "quit" ? app.terminate() : app.activate(options: [])
            guard accepted else { throw refused }
            return ["ok": true, "requested": true]
        }
        guard AXIsProcessTrusted() else { throw SnapshotError("Accessibility permission is unavailable.") }
        let entries = try windows(app)
        if ["page_target", "window_status", "window_frame"].contains(request.action ?? "") {
            return try await target(request, app: app, entries: entries)
        }
        if request.action == "windows" {
            return ["windows": entries.map { ["id": $0.id, "title": $0.title, "minimized": $0.minimized] as JSON }]
        }
        try Input.idle()
        guard !app.isTerminated else { throw unavailable }
        switch request.action {
        case "activate":
            guard let window = request.window else { throw unavailable }
            let entry = try select(entries, id: window)
            if entry.minimized {
                guard AXUIElementSetAttributeValue(entry.element, kAXMinimizedAttribute as CFString,
                                                   kCFBooleanFalse) == .success else { throw refused }
            }
            guard AXUIElementPerformAction(entry.element, kAXRaiseAction as CFString) == .success,
                  app.activate(options: []) else { throw refused }
        case "minimize", "restore":
            let entry = try select(entries, id: request.window)
            guard AXUIElementSetAttributeValue(entry.element, kAXMinimizedAttribute as CFString,
                                               request.action == "minimize" ? kCFBooleanTrue : kCFBooleanFalse) == .success
            else { throw refused }
        case "close":
            let entry = try select(entries, id: request.window)
            let button = try Input.element(entry.element, kAXCloseButtonAttribute)
            try Input.validate(button, pid: app.processIdentifier, window: entry.element)
            guard AXUIElementPerformAction(button, kAXPressAction as CFString) == .success else { throw refused }
        case "controls", "press", "set_text":
            return try interact(request, app: app, window: select(entries, id: request.window))
        default:
            throw SnapshotError("Unsupported workspace action.")
        }
        return ["ok": true, "requested": true]
    }
}

// No screen or microphone access. Receive bounded JPEG frames on a private pipe,
// write H.264 with real presentation times, and finalize only on explicit EOF.
private enum MovieWriter {
    static func encode(_ path: String) async throws {
        let output = URL(fileURLWithPath: path)
        let writer = try AVAssetWriter(outputURL: output, fileType: .mp4)
        var input: AVAssetWriterInput?
        var adaptor: AVAssetWriterInputPixelBufferAdaptor?
        var previous = -1
        var count = 0
        let invalid = SnapshotError("Unable to encode the selected target.")
        while let line = readLine() {
            try autoreleasepool {
                let parts = line.split(separator: " ", maxSplits: 1)
                guard parts.count == 2, let ms = Int(parts[0]), ms > previous, ms <= 305000,
                      count < 1800, parts[1].count < 8 * 1024 * 1024,
                      let bytes = Data(base64Encoded: String(parts[1])),
                      let source = CGImageSourceCreateWithData(bytes as CFData, nil),
                      let image = CGImageSourceCreateThumbnailAtIndex(source, 0, [
                        kCGImageSourceCreateThumbnailFromImageAlways: true,
                        kCGImageSourceThumbnailMaxPixelSize: 1440
                      ] as CFDictionary) else { throw invalid }
                if input == nil {
                    let w = image.width & ~1, h = image.height & ~1
                    let channel = AVAssetWriterInput(mediaType: .video, outputSettings: [
                        AVVideoCodecKey: AVVideoCodecType.h264, AVVideoWidthKey: w, AVVideoHeightKey: h,
                        AVVideoCompressionPropertiesKey: [AVVideoAverageBitRateKey: 2_000_000]
                    ])
                    let pixels = AVAssetWriterInputPixelBufferAdaptor(assetWriterInput: channel,
                        sourcePixelBufferAttributes: [kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA,
                        kCVPixelBufferWidthKey as String: w, kCVPixelBufferHeightKey as String: h])
                    guard writer.canAdd(channel) else { throw invalid }
                    writer.add(channel)
                    guard writer.startWriting() else { throw invalid }
                    writer.startSession(atSourceTime: .zero)
                    input = channel
                    adaptor = pixels
                }
                guard let channel = input, let pixels = adaptor, let pool = pixels.pixelBufferPool else { throw invalid }
                var target: CVPixelBuffer?
                guard CVPixelBufferPoolCreatePixelBuffer(nil, pool, &target) == kCVReturnSuccess,
                      let block = target else { throw invalid }
                CVPixelBufferLockBaseAddress(block, [])
                let w = CVPixelBufferGetWidth(block), h = CVPixelBufferGetHeight(block)
                let context = CGContext(data: CVPixelBufferGetBaseAddress(block), width: w, height: h,
                    bitsPerComponent: 8, bytesPerRow: CVPixelBufferGetBytesPerRow(block),
                    space: CGColorSpaceCreateDeviceRGB(),
                    bitmapInfo: CGBitmapInfo.byteOrder32Little.rawValue | CGImageAlphaInfo.noneSkipFirst.rawValue)
                context?.draw(image, in: CGRect(x: 0, y: 0, width: w, height: h))
                CVPixelBufferUnlockBaseAddress(block, [])
                let deadline = ProcessInfo.processInfo.systemUptime + 2
                while !channel.isReadyForMoreMediaData, ProcessInfo.processInfo.systemUptime < deadline {
                    Thread.sleep(forTimeInterval: 0.005)
                }
                guard context != nil, channel.isReadyForMoreMediaData,
                      pixels.append(block, withPresentationTime: CMTime(value: Int64(ms), timescale: 1000))
                else { throw invalid }
                previous = ms
                count += 1
            }
        }
        guard count >= 2, let channel = input else { throw invalid }
        writer.endSession(atSourceTime: CMTime(value: Int64(previous + 200), timescale: 1000))
        channel.markAsFinished()
        await writer.finishWriting()
        guard writer.status == .completed else { throw invalid }
    }
}
