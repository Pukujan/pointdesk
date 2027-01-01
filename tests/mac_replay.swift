// In-memory synthetic test. No display, voice or desktop access.
import AVFoundation
import VideoToolbox
import CoreImage

func fakePixels(_ i: Int) -> CVPixelBuffer {
    var buffer: CVPixelBuffer?
    precondition(CVPixelBufferCreate(nil, 480, 270, kCVPixelFormatType_32BGRA,
        [kCVPixelBufferIOSurfacePropertiesKey: [:]] as CFDictionary, &buffer) == kCVReturnSuccess)
    let grid = CIImage(color: CIColor(red: 0.12, green: 0.16, blue: 0.24)).cropped(to: CGRect(x: 0, y: 0, width: 480, height: 270))
    let block = CIImage(color: CIColor(red: 1, green: 0.6, blue: 0.1))
        .cropped(to: CGRect(x: (i * 3) % 400, y: 88, width: 64, height: 64))
    ReplayMedia.context.render(block.composited(over: grid), to: buffer!)
    return buffer!
}

@main
enum ReplayTest {
    static func main() async throws {
        var history = ReplayTimeline()
        let folder = FileManager.default.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: false)
        defer { try? FileManager.default.removeItem(at: folder) }
        let start = ReplayMedia.now
        // Two independent encoder sessions simulate a pause/resume at 2 seconds.
        for part in 0..<2 {
            let session = try ReplayMedia.encoder(width: 480, height: 270)
            for i in (part*60)..<(part*60+60) {
                let time = Double(i) / 30
                try ReplayMedia.encode(fakePixels(i), at: time, in: session) { packet in
                    guard let packet else { fatalError("Encoder error") }
                    history.append(packet)
                }
            }
            VTCompressionSessionCompleteFrames(session, untilPresentationTimeStamp: .invalid)
            VTCompressionSessionInvalidate(session)
        }
        print("Encoded 120 frames in", ReplayMedia.now - start, "seconds. Groups",history.video.count,"bytes",history.bytes)
        precondition(history.video.count >= 4 && history.video.flatMap { $0 }.count > 100)
        let temporary = Access(root: folder)
        let diagnostic = try ReplayStore(access: temporary, microphone: false, diagnostic: true)
        let first = history.video[0][0]
        precondition(!diagnostic.append(first))
        diagnostic.resume()
        precondition(diagnostic.append(first))
        precondition(!diagnostic.append(first))
        for mode in ["status", "still", "clip", "motion", "mark"] {
            do {
                _ = try diagnostic.response(Data("{\"mode\":\"\(mode)\"}".utf8))
                fatalError("A client read a private diagnostic")
            } catch let failure as ReplayFailure {
                precondition(failure.errorDescription == "Recording check is private.")
            }
        }
        diagnostic.clear()
        let ordinary = try ReplayStore(access: temporary, microphone: false)
        func phase() throws -> String {
            let data = try ordinary.response(Data(#"{"mode":"status"}"#.utf8))
            return (try JSONSerialization.jsonObject(with: data) as! [String:Any])["state"] as! String
        }
        ordinary.resume()
        let initial = try phase()
        precondition(initial == "starting")
        precondition(ordinary.append(first))
        let ready = try phase()
        precondition(ready == "recording")
        ordinary.clear()
        let tone = (0..<320).map { Int16(10000 * sin(Double($0) * 0.2)) }
        for i in 0..<200 {
            history.append(ReplaySound(time: Double(i)/50, pcm: (55...89).contains(i) ? tone : [Int16](repeating: 0,count: 320)))
        }
        precondition(history.speech.count == 1)
        var ink = MarkerTrail()
        ink.begin(CGPoint(x: -215,y: 210),at: 15,duration: 10)
        _ = ink.extend(CGPoint(x: -110,y: 210),at: 15.1,duration: 10)
        ink.end()
        let t0 = ReplayMedia.now
        let pic = try ReplayMedia.marked(fakePixels(40),ink:ink,screen:CGRect(x:-480,y:0,width:480,height:270),at:15.1)
        history.mark(ReplayMark(time: 1.3, jpeg: pic))
        print("Pen image produced in",ReplayMedia.now - t0)
        func request(_ values: [String: Any]) throws -> [String: Any] {
            let request = try JSONDecoder().decode(ReplayQuery.self, from: JSONSerialization.data(withJSONObject: values))
            return try history.reply(request,duration:4,state:"paused",microphone:true,export:{ _ in },folder: folder)
        }
        let image = try request(["mode":"mark"])
        precondition((image["images"] as? [String])?.first == pic.base64EncodedString())
        let preview = try request(["mode":"motion","end":3.7,"seconds":3.3,"count":7])
        let frames = preview["images"] as! [String]
        precondition(frames.count == 7 && Set(frames).count == 7)
        print("Time ordered frames",preview["times"]!)
        let spoken = try request(["mode":"still","anchor":"speech"])
        precondition((spoken["times"] as! [Double])[0] > 1.9)
        for withVoice in [false,true] {
            let result = try request(["mode":"clip","seconds":2.3,"end":3.1,"audio":withVoice])
            let url = folder.appendingPathComponent(result["clip"] as! String)
            let asset = AVURLAsset(url:url)
            let duration = try await asset.load(.duration).seconds
            let streams = try await asset.load(.tracks)
            print("MP4 duration",duration,"tracks",streams.map(\.mediaType))
            precondition(abs(duration - 2.3) < 0.1 && streams.contains { $0.mediaType == .video })
            precondition(streams.contains { $0.mediaType == .audio } == withVoice)
            let reader = try AVAssetReader(asset:asset)
            let output = AVAssetReaderTrackOutput(track:streams.first { $0.mediaType == .video }!,
                outputSettings:[kCVPixelBufferPixelFormatTypeKey as String:kCVPixelFormatType_32BGRA])
            reader.add(output)
            precondition(reader.startReading())
            var samples = 0
            while output.copyNextSampleBuffer() != nil { samples += 1 }
            precondition(samples >= 65 && samples < 74, "Expected 69 decoded frames, received \(samples)")
        }
        if CommandLine.arguments.count == 2 {
            let root = URL(fileURLWithPath: CommandLine.arguments[1], isDirectory: true)
            guard root.lastPathComponent == ".pointdesk", root.deletingLastPathComponent().lastPathComponent.hasPrefix("pd-test-")
            else { throw ReplayFailure("Expected a test home.") }
            try serve(history, access: Access(root: root))
        }
        var idle = ReplayTimeline()
        let slow = try ReplayMedia.encoder(width: 480, height: 270)
        let staticPixels = fakePixels(0)
        for i in 0...6 {
            try ReplayMedia.encode(staticPixels, at: Double(i), in: slow) { frame in
                if let frame { idle.append(frame) }
            }
        }
        VTCompressionSessionCompleteFrames(slow, untilPresentationTimeStamp: .invalid)
        VTCompressionSessionInvalidate(slow)
        let quiet = try JSONDecoder().decode(ReplayQuery.self, from: Data(#"{"mode":"clip","seconds":2.3,"end":5.75}"#.utf8))
        let clip = try idle.reply(quiet, duration: 6, state: "paused", microphone: false, export: { _ in }, folder: folder)
        let slowAsset = AVURLAsset(url: folder.appendingPathComponent(clip["clip"] as! String))
        let actual = try await slowAsset.load(.duration).seconds
        print("Idle screen clip duration", actual)
        precondition(abs(actual - 2.3) < 0.075, "Idle screen clip cut short")
        history.prune(at: 301.5)
        precondition(history.first >= 1.5 && history.first < 3 && history.marks.isEmpty)
        var saturated = ReplayTimeline()
        for i in 0..<40 { saturated.mark(ReplayMark(time: Double(i), jpeg: pic)) }
        precondition(saturated.marks.count == 32 && saturated.marks.first?.time == 39)
        let huge = Data(count: 1024 * 1024)
        for i in 0..<20 { saturated.mark(ReplayMark(time: 40 + Double(i), jpeg: huge)) }
        precondition(saturated.marks.count == 16)
        history.prune(at: 305)
        precondition(history.video.isEmpty && history.bytes == 0 && history.marks.isEmpty && history.speech.isEmpty)
        print("PASS: mark, motion, voice anchor, decodable video with and without audio, expiry")
    }

    static func serve(_ history: ReplayTimeline, access: Access) throws {
        var host = 100.0
        let store = try ReplayStore(access: access, microphone: true, clock: { host })
        let bridge = ReplayBridge(store)
        try bridge.open()
        defer { bridge.stop() }
        let other = ReplayBridge(store)
        do {
            try other.open()
            fatalError("A second recorder took over")
        } catch is ReplayFailure {}
        precondition(store.resume() == 100)
        for frame in history.video.flatMap({ $0 }) where frame.time < 2 { store.append(frame) }
        for sound in history.sounds where sound.time < 2 { store.append(sound) }
        store.mark(history.marks[0])
        host += 2
        store.pause(finish: false)
        host += 60
        precondition(store.status().elapsed == 2 && !store.status().expired)
        precondition(store.resume() == 160)
        for frame in history.video.flatMap({ $0 }) where frame.time >= 2 { store.append(frame) }
        host += 2
        store.pause(finish: true)
        precondition(store.status().elapsed == 4)
        print("READY")
        fflush(stdout)
        guard readLine() == "expire" else { return }
        host += ReplayStore.retention
        precondition(store.status().expired)
        do {
            _ = try store.response(Data(#"{"mode":"status"}"#.utf8))
            fatalError("Expired replay was readable")
        } catch is ReplayFailure {}
        bridge.stop()
        let files = try FileManager.default.contentsOfDirectory(atPath: store.folder.path)
        precondition(!files.contains { $0.hasSuffix(".mp4") })
        print("PASS: pause/resume, single owner, private bridge, expiry and cleanup")
    }
}
