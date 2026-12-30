// Decode every frame. Both a moving intended colour and absence of the
// other fixture's colour are required. A static/front-window video fails.
import AppKit
import Foundation
import AVFoundation

@main struct VerifyMovie {
    static func main() async throws {
        if CommandLine.arguments[1] == "--observe" {
            let root = URL(fileURLWithPath: CommandLine.arguments[2])
            let center = NSWorkspace.shared.notificationCenter
            let token = center.addObserver(forName: NSWorkspace.didActivateApplicationNotification,
                                           object: nil, queue: .main) { event in
                let app = event.userInfo?[NSWorkspace.applicationUserInfoKey] as? NSRunningApplication
                if app?.bundleIdentifier == "com.google.Chrome" {
                    try? Data().write(to: root.appendingPathComponent("chrome-activated"))
                }
            }
            defer { center.removeObserver(token) }
            try Data().write(to: root.appendingPathComponent("watching"))
            while !FileManager.default.fileExists(atPath: root.appendingPathComponent("finished").path) {
                try await Task.sleep(nanoseconds: 50_000_000)
            }
            return
        }
        let url = URL(fileURLWithPath: CommandLine.arguments[1])
        let green = CommandLine.arguments[2] == "green"
        let asset = AVURLAsset(url: url)
        let tracks = try await asset.loadTracks(withMediaType: .video)
        let audio = try await asset.loadTracks(withMediaType: .audio)
        guard tracks.count == 1, audio.isEmpty else { exit(1) }
        let reader = try AVAssetReader(asset: asset)
        let output = AVAssetReaderTrackOutput(track: tracks[0], outputSettings: [
            kCVPixelBufferPixelFormatTypeKey as String: kCVPixelFormatType_32BGRA])
        reader.add(output)
        guard reader.startReading() else { exit(1) }
        var centers = [Int]()
        while let frame = output.copyNextSampleBuffer(), let buffer = frame.imageBuffer {
            CVPixelBufferLockBaseAddress(buffer, .readOnly)
            defer { CVPixelBufferUnlockBaseAddress(buffer, .readOnly) }
            let w = CVPixelBufferGetWidth(buffer), h = CVPixelBufferGetHeight(buffer)
            let bytes = CVPixelBufferGetBaseAddress(buffer)!.assumingMemoryBound(to: UInt8.self)
            var sum = 0, found = 0, wrong = 0
            for y in stride(from: 0, to: h, by: 3) {
                for x in stride(from: 0, to: w, by: 3) {
                    let i = CVPixelBufferGetBytesPerRow(buffer) * y + x * 4
                    let b = bytes[i], g = bytes[i+1], r = bytes[i+2]
                    let good = Int(g) > max(Int(r), Int(b)) + 85 && g > 170
                    let bad = min(Int(b), Int(r)) > Int(g) + 85 && r > 165
                    if green ? good : bad { found += 1; sum += x }
                    if green ? bad : good { wrong += 1 }
                }
            }
            if found < 8 || wrong > 2 {
                print("FAIL frame", centers.count, "expected pixels", found, "outside", wrong)
                exit(2)
            }
            centers.append(sum / found)
        }
        print("Decoded", centers.count, "frames, motion span", (centers.max() ?? 0) - (centers.min() ?? 0))
        guard reader.status == .completed, centers.count > 2, centers.max()! - centers.min()! > 5 else { exit(3) }
    }
}
