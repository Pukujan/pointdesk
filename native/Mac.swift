import AppKit
import ApplicationServices
import Carbon.HIToolbox
import Foundation
import CoreGraphics
import ScreenCaptureKit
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
    let app, target, display, action, button, key, text: String?
    let width, height, x, y, lines: Int?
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

// Never identify a window by its title. Titles can contain private document names.
struct Window {
    let pid: pid_t
    let number: CGWindowID
    let bounds: CGRect
    let layer: Int
    var identifier: String { "\(pid):\(number):\(bounds)" }

    static func visible() -> [Window] {
        let list = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements],
                                              kCGNullWindowID) as? [JSON] ?? []
        return list.compactMap { info in
            guard let pid = info[kCGWindowOwnerPID as String] as? pid_t,
                  let number = info[kCGWindowNumber as String] as? CGWindowID,
                  let layer = info[kCGWindowLayer as String] as? Int,
                  let raw = info[kCGWindowBounds as String] as? JSON,
                  let bounds = CGRect(dictionaryRepresentation: raw as CFDictionary),
                  !bounds.isEmpty else { return nil }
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

extension Frame {
    func result(app: String, target: String, display: String) throws -> JSON {
        ["app": app, "target": target, "display": display,
         "width": image.width, "height": image.height,
         "x": Int(point.x), "y": Int(point.y),
         "mime": "image/jpeg", "data": try jpeg().base64EncodedString()]
    }

    @MainActor
    static func capture() async throws -> JSON {
        guard CGPreflightScreenCaptureAccess() else {
            throw SnapshotError("Screen recording access is unavailable for this process.")
        }
        let content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
        let screen = try Display(at: Display.pointer())
        guard let display = content.displays.first(where: { $0.displayID == screen.id }) else {
            throw SnapshotError("Display unavailable. Request a new snapshot.")
        }
        let filter = SCContentFilter(display: display, excludingWindows: [])
        let config = SCStreamConfiguration()
        let bounds = screen.bounds
        let factor = min(CGFloat(filter.pointPixelScale), 1920 / max(bounds.width, bounds.height))
        config.width = max(1, Int((bounds.width * factor).rounded()))
        config.height = max(1, Int((bounds.height * factor).rounded()))
        config.showsCursor = true
        config.scalesToFit = true
        config.capturesAudio = false

        let front = Foreground(windows: Window.visible())
        let sample = try Display.pointer()
        guard bounds.contains(sample) else {
            throw SnapshotError("Pointer changed displays. Request a new snapshot.")
        }
        let image = try await SCScreenshotManager.captureImage(contentFilter: filter, configuration: config)
        let current = Foreground(windows: Window.visible())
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

private let stale = SnapshotError("The foreground window or display changed. Request a fresh snapshot.")
private let protected = SnapshotError("No usable foreground target. Protected fields, dialogs and system controls are unavailable.")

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

    static func validate(_ element: AXUIElement, pid: pid_t, window: AXUIElement) throws {
        var owner: pid_t = 0
        guard AXUIElementGetPid(element, &owner) == .success, owner == pid else { throw protected }
        var current = element
        for _ in 0..<40 {
            if CFEqual(current, window) { return }
            guard let role = attribute(current, kAXRoleAttribute) as? String,
                  role != kAXSheetRole, role != kAXWindowRole,
                  attribute(current, kAXSubroleAttribute) as? String != kAXSecureTextFieldSubrole else {
                throw protected
            }
            current = try self.element(current, kAXParentAttribute)
        }
        throw protected
    }

    // The AX and Window Server APIs do not expose a shared public window ID.
    // Also check the global frame to reject another focused window of the same app.
    static func matches(_ element: AXUIElement, _ bounds: CGRect) -> Bool {
        guard let xy = attribute(element, kAXPositionAttribute),
              let wh = attribute(element, kAXSizeAttribute),
              CFGetTypeID(xy) == AXValueGetTypeID(), CFGetTypeID(wh) == AXValueGetTypeID() else {
            return false
        }
        var origin = CGPoint.zero
        var size = CGSize.zero
        guard AXValueGetValue(xy as! AXValue, .cgPoint, &origin),
              AXValueGetValue(wh as! AXValue, .cgSize, &size) else { return false }
        let frame = CGRect(origin: origin, size: size)
        return bounds.insetBy(dx: -1, dy: -1).contains(frame)
            && frame.insetBy(dx: -1, dy: -1).contains(bounds)
    }

    static func verifyAX(_ window: Window, point: CGPoint?, typing: Bool) throws -> AXUIElement {
        let app = AXUIElementCreateApplication(window.pid)
        let focusedWindow = try element(app, kAXFocusedWindowAttribute)
        guard matches(focusedWindow, window.bounds),
              attribute(focusedWindow, kAXSubroleAttribute) as? String == kAXStandardWindowSubrole,
              attribute(focusedWindow, kAXModalAttribute) as? Bool != true,
              let children = attribute(focusedWindow, kAXChildrenAttribute) as? [AXUIElement],
              !children.contains(where: { attribute($0, kAXRoleAttribute) as? String == kAXSheetRole }) else {
            throw protected
        }
        let focused = try element(app, kAXFocusedUIElementAttribute)
        try validate(focused, pid: window.pid, window: focusedWindow)
        if typing {
            guard let role = attribute(focused, kAXRoleAttribute) as? String,
                  [kAXTextFieldRole, kAXTextAreaRole, kAXComboBoxRole].contains(role) else {
                throw SnapshotError("Focus an editable text field before typing.")
            }
        }
        if let point = point {
            var hit: AXUIElement?
            guard AXUIElementCopyElementAtPosition(AXUIElementCreateSystemWide(), Float(point.x),
                                                    Float(point.y), &hit) == .success,
                  let hit = hit else { throw protected }
            try validate(hit, pid: window.pid, window: focusedWindow)
        }
        return focused
    }

    @MainActor
    static func resolve(_ request: Request) throws -> (Window, CGPoint?) {
        guard let width = request.width, let height = request.height,
              (1...1920).contains(width), (1...1920).contains(height) else { throw stale }
        let display = try Display(at: Display.pointer())
        let windows = Window.visible()
        let front = Foreground(windows: windows)
        guard display.identifier(width: width, height: height) == request.display,
              front.app == request.app, front.target == request.target,
              let window = front.window, window.bounds.intersects(display.bounds) else { throw stale }
        let restricted = ["com.apple.systempreferences", "com.apple.securityagent", "com.apple.loginwindow",
                          "com.apple.authorizationhost", "com.apple.passwords", "com.apple.keychainaccess",
                          "com.apple.securityuiagent", "com.apple.coreauthui", "unknown"]
        guard !restricted.contains(front.app.lowercased()) else { throw protected }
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

    static func post(_ events: CGEvent?...) throws {
        guard events.allSatisfy({ $0 != nil }) else { throw SnapshotError("Could not prepare events.") }
        for event in events.compactMap({ $0 }) {
            event.flags = []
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
            guard let point = point, request.button == "left" || request.button == "right" else {
                throw SnapshotError("Invalid mouse button.")
            }
            let right = request.button == "right"
            let button: CGMouseButton = right ? .right : .left
            let down = CGEvent(mouseEventSource: nil, mouseType: right ? .rightMouseDown : .leftMouseDown,
                               mouseCursorPosition: point, mouseButton: button)
            let up = CGEvent(mouseEventSource: nil, mouseType: right ? .rightMouseUp : .leftMouseUp,
                             mouseCursorPosition: point, mouseButton: button)
            down?.setIntegerValueField(.mouseEventClickState, value: 1)
            up?.setIntegerValueField(.mouseEventClickState, value: 1)
            try post(down, up)
        case "scroll":
            guard let point = point, let lines = request.lines, (-20...20).contains(lines), lines != 0 else {
                throw SnapshotError("Invalid scroll distance.")
            }
            let event = CGEvent(scrollWheelEvent2Source: nil, units: .line, wheelCount: 1,
                                wheel1: -Int32(lines), wheel2: 0, wheel3: 0)
            event?.location = point
            try post(event)
        case "key":
            let keys = ["enter": kVK_Return, "escape": kVK_Escape, "tab": kVK_Tab,
                        "backspace": kVK_Delete, "up": kVK_UpArrow, "down": kVK_DownArrow,
                        "left": kVK_LeftArrow, "right": kVK_RightArrow]
            guard let key = request.key, let code = keys[key] else { throw SnapshotError("Unsupported key.") }
            try post(CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(code), keyDown: true),
                     CGEvent(keyboardEventSource: nil, virtualKey: CGKeyCode(code), keyDown: false))
        case "type":
            guard let text = request.text, (1...512).contains(text.utf16.count),
                  !text.unicodeScalars.contains(where: {
                      [.control, .surrogate, .lineSeparator, .paragraphSeparator].contains($0.properties.generalCategory)
                  }) else {
                throw SnapshotError("Expected 1 to 512 plain UTF-16 units without control characters.")
            }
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
        switch request.op {
        case "test":
            return try Frame.fixture().result(app: "pointdesk.test", target: "synthetic", display: "synthetic")
        case "status":
            return ["app": NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? "unknown",
                    "capture": CGPreflightScreenCaptureAccess(), "control": Input.permitted,
                    "accessibility": AXIsProcessTrusted(), "post_events": CGPreflightPostEventAccess()]
        case "capture":
            return try await Frame.capture()
        case "act":
            return try Input.perform(request)
        default:
            throw SnapshotError("Unknown operation.")
        }
    }

    @MainActor
    static func main() async {
        // Run only from a local setup command. Never reachable via an MCP tool.
        if CommandLine.arguments.dropFirst().first == "--request-accessibility" {
            let prompt = kAXTrustedCheckOptionPrompt.takeUnretainedValue() as String
            let trusted = AXIsProcessTrustedWithOptions([prompt: true] as CFDictionary)
            print(trusted ? "Accessibility already granted." : "Accessibility requested. Approval is pending.")
            return
        }
        let result: JSON
        do {
            guard let line = readLine() else { throw SnapshotError("A request is required.") }
            let request = try JSONDecoder().decode(Request.self, from: Data(line.utf8))
            result = try await execute(request)
        } catch {
            result = ["error": error.localizedDescription]
        }
        if var output = try? JSONSerialization.data(withJSONObject: result, options: [.withoutEscapingSlashes]) {
            output.append(10)
            FileHandle.standardOutput.write(output)
        }
    }
}
