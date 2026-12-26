import AppKit

// A pointer and the same cyan ring used in a PointDesk capture. Generate all
// icon sizes locally so the application bundle needs no downloaded assets.
enum AppIcon {
    static func write(to folder: URL) throws {
        for size in [16, 32, 128, 256, 512] {
            for scale in [1, 2] {
                let pixels = size * scale
                let bitmap = NSBitmapImageRep(bitmapDataPlanes: nil, pixelsWide: pixels, pixelsHigh: pixels,
                                              bitsPerSample: 8, samplesPerPixel: 4, hasAlpha: true,
                                              isPlanar: false, colorSpaceName: .deviceRGB,
                                              bytesPerRow: 0, bitsPerPixel: 0)!
                let context = NSGraphicsContext(bitmapImageRep: bitmap)!.cgContext
                context.scaleBy(x: CGFloat(pixels) / 1024, y: CGFloat(pixels) / 1024)
                let ink = CGColor(srgbRed: 0.055, green: 0.098, blue: 0.135, alpha: 1)
                let cyan = CGColor(srgbRed: 0.18, green: 0.93, blue: 0.98, alpha: 1)
                context.addPath(CGPath(roundedRect: CGRect(x: 92, y: 92, width: 840, height: 840),
                                       cornerWidth: 195, cornerHeight: 195, transform: nil))
                context.setFillColor(ink)
                context.fillPath()
                context.setStrokeColor(cyan)
                context.setLineWidth(70)
                context.strokeEllipse(in: CGRect(x: 237, y: 332, width: 454, height: 454))
                let pointer = CGMutablePath()
                pointer.move(to: CGPoint(x: 457, y: 576))
                for (x,y) in [(809,435),(677,395),(790,277),(709,205),(599,326),(545,204)] {
                    pointer.addLine(to: CGPoint(x: x, y: y))
                }
                pointer.closeSubpath()
                context.setLineJoin(.round)
                context.setStrokeColor(ink)
                context.setLineWidth(69)
                context.addPath(pointer)
                context.strokePath()
                context.setLineWidth(14)
                context.setStrokeColor(.white)
                context.setFillColor(.white)
                context.addPath(pointer)
                context.drawPath(using: .fillStroke)
                let suffix = scale == 2 ? "@2x" : ""
                let filename = "icon_\(size)x\(size)\(suffix).png"
                guard let png = bitmap.representation(using: .png, properties: [:]) else { throw Access.Failure.write }
                try png.write(to: folder.appendingPathComponent(filename))
            }
        }
    }
}
