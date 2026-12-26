// Deterministic bitmap tests. Optional --check-panel instantiates a hidden,
// offscreen AppKit panel without ordering it on screen or sending any events.
import AppKit

private struct Raster {
    let width = 128, height = 80
    let pixels: [UInt8]

    init(_ ink: MarkerTrail, at time: TimeInterval, origin: CGFloat = 0) {
        let width = 128, height = 80
        var buffer = [UInt8](repeating: 0, count: 4 * width * height)
        buffer.withUnsafeMutableBytes { bytes in
            let bitmap = CGContext(data: bytes.baseAddress, width: width, height: height,
                                   bitsPerComponent: 8, bytesPerRow: 4 * width,
                                   space: CGColorSpace(name: CGColorSpace.sRGB)!,
                                   bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue
                                    | CGBitmapInfo.byteOrder32Big.rawValue)!
            bitmap.translateBy(x: -origin, y: CGFloat(height))
            bitmap.scaleBy(x: 1, y: -1)
            ink.draw(in: bitmap, clip: CGRect(x: origin, y: 0, width: CGFloat(width), height: CGFloat(height)),
                     at: time)
        }
        pixels = buffer
    }

    func rgba(_ x: Int, _ y: Int) -> [Int] {
        let index = (y * width + x) * 4
        return pixels[index..<(index + 4)].map(Int.init)
    }

    func alpha(_ x: Int, _ y: Int) -> Int { rgba(x, y)[3] }
}

@main
struct MarkerChecks {
    @MainActor
    static func checkPanel() {
        _ = NSApplication.shared
        let marker = Marker()
        let panel = MarkerPanel(frame: CGRect(x: -100_000, y: -100_000, width: 100, height: 100),
                                marker: marker)
        precondition(!panel.isVisible && !panel.canBecomeMain && !panel.canBecomeKey)
        precondition(!panel.hidesOnDeactivate && !panel.isOpaque && panel.ignoresMouseEvents)
        precondition(panel.styleMask.contains(.nonactivatingPanel))
        precondition(panel.collectionBehavior.isSuperset(of: [.canJoinAllSpaces, .canJoinAllApplications,
                                                              .fullScreenAuxiliary, .stationary, .ignoresCycle]))
        precondition(panel.level.rawValue < NSWindow.Level.mainMenu.rawValue)
        panel.intercept(true)
        precondition(!panel.ignoresMouseEvents && panel.acceptsMouseMovedEvents)
        precondition(panel.backgroundColor.alphaComponent > 0 && panel.backgroundColor.alphaComponent < 0.01)
        panel.intercept(false)
        precondition(panel.ignoresMouseEvents && !panel.acceptsMouseMovedEvents)
        precondition(panel.backgroundColor.alphaComponent == 0 && !panel.isVisible)
        print("PASS: offscreen non-key panel, Space flags, hit region and click-through reset")
    }

    @MainActor
    static func main() {
        for seconds in [10.0, 15.0, 20.0] {
            var dot = MarkerTrail()
            dot.begin(CGPoint(x: 54, y: 24), at: 5, duration: seconds)
            dot.end()
            precondition(!dot.isEmpty && dot.bounds.contains(CGPoint(x: 54, y: 24)))
            let start = Raster(dot, at: 5)
            let center = start.rgba(54, 24)
            precondition(center[0] < 50 && center[1] > 200 && center[2] > 225 && center[3] == 255)
            let edge = start.rgba(56, 24)
            precondition(edge[1] < 100 && edge[3] > 220, "Expected a visible dark outline")
            precondition(start.alpha(60, 24) == 0, "Background must be clear")
            var previous = 1.0
            for i in 1...100 {
                let alpha = MarkerTrail.opacity(age: seconds * Double(i) / 100, duration: seconds)
                precondition(alpha >= 0 && alpha < previous)
                previous = alpha
            }
            let halfway = Raster(dot, at: 5 + seconds * 0.5).alpha(54, 24)
            let late = Raster(dot, at: 5 + seconds * 0.9).alpha(54, 24)
            precondition(halfway < 255 && halfway > late && late > 0)
            dot.expire(at: 5 + seconds)
            precondition(dot.isEmpty && dot.bounds.isNull && Raster(dot, at: 5 + seconds).pixels.allSatisfy { $0 == 0 })
        }

        var ink = MarkerTrail()
        ink.begin(CGPoint(x: 12, y: 20), at: 0, duration: 10)
        _ = ink.extend(CGPoint(x: 48, y: 20), at: 3, duration: 10)
        _ = ink.extend(CGPoint(x: 90, y: 20), at: 6, duration: 10)
        ink.end()
        let fading = Raster(ink, at: 9)
        precondition(fading.alpha(12, 20) < fading.alpha(48, 20))
        precondition(fading.alpha(48, 20) < fading.alpha(90, 20), "Each point must age independently")
        ink.expire(at: 10)
        let recent = Raster(ink, at: 10)
        precondition(recent.alpha(12, 20) == 0 && recent.alpha(90, 20) > 0)

        ink.begin(CGPoint(x: 18, y: 62), at: 11, duration: 20)
        _ = ink.extend(CGPoint(x: 48, y: 38), at: 11, duration: 20)
        _ = ink.extend(CGPoint(x: 78, y: 62), at: 11, duration: 20)
        ink.end()
        let curve = Raster(ink, at: 11)
        precondition(curve.alpha(48, 44) > 200 && curve.alpha(48, 38) == 0, "Midpoint smoothing")
        precondition(curve.alpha(72, 30) == 0, "Separate strokes must never be joined")
        ink.begin(CGPoint(x: 110, y: 64), at: 12, duration: 10)
        ink.end()
        ink.expire(at: 22)
        let mixed = Raster(ink, at: 22)
        precondition(mixed.alpha(48, 44) > 0 && mixed.alpha(110, 64) == 0)
        ink.expire(at: 31)
        precondition(ink.isEmpty)

        var across = MarkerTrail()
        across.begin(CGPoint(x: -16, y: 44), at: 0, duration: 10)
        _ = across.extend(CGPoint(x: 16, y: 44), at: 0, duration: 10)
        across.end()
        let left = Raster(across, at: 0, origin: -128)
        let right = Raster(across, at: 0)
        precondition(left.alpha(127, 44) == 255 && right.alpha(0, 44) == 255)
        precondition(left.alpha(0, 44) == 0 && right.alpha(127, 44) == 0)
        print("PASS: freehand curves, individual 10/15/20 s fades, clear background and two-display clipping")
        if CommandLine.arguments.contains("--check-panel") { checkPanel() }
    }
}
