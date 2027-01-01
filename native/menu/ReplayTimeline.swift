import AVFoundation
import CoreImage
import VideoToolbox

struct ReplayFailure: LocalizedError {
    let errorDescription: String?
    init(_ message: String) { errorDescription = message }
}

struct ReplayQuery: Decodable {
    let mode: String
    let end, ago, seconds: Double?
    let anchor: String?
    let count, back: Int?
    let audio: Bool?
}

struct ReplayPacket {
    let sample: CMSampleBuffer
    var time: Double { sample.presentationTimeStamp.seconds }
    var sync: Bool {
        let attachments = CMSampleBufferGetSampleAttachmentsArray(sample, createIfNecessary: false)
        return ((attachments as? [[String: Any]])?.first?[kCMSampleAttachmentKey_NotSync as String] as? Bool) != true
    }
}

struct ReplaySound {
    let time: Double
    let pcm: [Int16]
    var end: Double { time + Double(pcm.count) / 16000 }
}

struct ReplayMark {
    let time: Double
    let jpeg: Data
}

// A snapshot of the index, not a copy of the encoded frame payloads. All times
// use the recording clock. Paused wall time never creates a hole in the movie.
struct ReplayTimeline {
    static let window = 300.0
    static let byteBudget = 128 * 1024 * 1024
    static let markBudget = 16 * 1024 * 1024
    private(set) var video = [[ReplayPacket]]()
    private(set) var bytes = 0
    private(set) var marks = [ReplayMark]()
    private(set) var sounds = [ReplaySound]()
    private(set) var speech = [ClosedRange<Double>]()
    private var soundStart = 0
    private var voiceStart: Double?
    private var lastVoice = 0.0
    private var noise = 0.002
    var first: Double { video.first?.first?.time ?? 0 }

    @discardableResult mutating func append(_ frame: ReplayPacket) -> Bool {
        guard frame.sample.totalSampleSize > 0, frame.time.isFinite, frame.time >= 0,
              frame.time > (video.last?.last?.time ?? -1) else { return false }
        if frame.sync { video.append([]) }
        guard !video.isEmpty else { return false }  // never keep undecodable deltas
        video[video.count - 1].append(frame)
        bytes += frame.sample.totalSampleSize
        prune(at: frame.time)
        return video.last?.last?.time == frame.time
    }

    mutating func mark(_ mark: ReplayMark) {
        marks.insert(mark, at: 0)
        while marks.count > 32 || marks.reduce(0, { $0 + $1.jpeg.count }) > Self.markBudget {
            marks.removeLast()
        }
    }

    mutating func append(_ sound: ReplaySound) {
        guard !sound.pcm.isEmpty, sound.time >= 0, sound.time.isFinite else { return }
        sounds.append(sound)
        // Activity anchors are approximate phrase ranges, never word timestamps.
        let rms = sqrt(sound.pcm.reduce(0.0) { $0 + Double($1) * Double($1) } / Double(sound.pcm.count)) / 32768
        if rms > max(0.008, min(0.04, noise * 3.5)) {
            if sound.time - lastVoice > 0.5 { voiceStart = nil }
            if voiceStart == nil { voiceStart = sound.time }
            lastVoice = sound.end
            if let start = voiceStart, lastVoice - start >= 0.1 {
                if speech.last?.lowerBound == start { speech.removeLast() }
                speech.append(start...lastVoice)
            }
        } else {
            noise = noise * 0.94 + rms * 0.06
        }
    }

    mutating func pause() { voiceStart = nil }

    mutating func prune(at time: Double) {
        let cutoff = time - Self.window
        while let group = video.first, let start = group.first?.time,
              start < cutoff || bytes > Self.byteBudget {
            for packet in group { bytes -= packet.sample.totalSampleSize }
            video.removeFirst()
        }
        let floor = max(first, cutoff)
        while soundStart < sounds.count && sounds[soundStart].time < floor { soundStart += 1 }
        if soundStart >= 128 { sounds.removeFirst(soundStart); soundStart = 0 }
        marks.removeAll { $0.time < cutoff }
        speech.removeAll { $0.upperBound < floor }
    }

    func reply(_ query: ReplayQuery, duration: Double, state: String, microphone: Bool,
               export: (URL) throws -> Void, folder: URL) throws -> [String: Any] {
        let back = query.back ?? 0
        guard back >= 0, back < 32 else { throw ReplayFailure("Invalid position in history.") }
        var info: [String: Any] = [
            "state": state, "elapsed": duration, "available_from": first, "microphone": microphone,
            "clock": "seconds since Record, excluding pauses", "historical": true
        ]
        if query.mode == "status" {
            info["marks"] = marks.map(\.time)
            info["speech_ranges"] = speech.suffix(32).reversed().map { [max(first,$0.lowerBound),$0.upperBound] }
            info["motion_ranges"] = video.suffix(300).compactMap { group -> [Double]? in
                guard group.count > 2, let a = group.first, let b = group.last else { return nil }
                return [a.time,b.time,Double(group.count)]
            }.suffix(32).map { $0 }
            info["frames"] = video.reduce(0) { $0 + $1.count }
            info["video_bytes"] = bytes
            return info
        }
        if query.mode == "mark" {
            guard marks.indices.contains(back) else { throw ReplayFailure("No retained pen-up image at that position.") }
            info["times"] = [marks[back].time]
            info["images"] = [marks[back].jpeg.base64EncodedString()]
            return info
        }
        let reference: Double
        switch query.anchor ?? "latest" {
        case "latest": reference = duration
        case "mark":
            guard marks.indices.contains(back) else { throw ReplayFailure("No such mark in this recording.") }
            reference = marks[back].time
        case "speech":
            guard speech.count > back else { throw ReplayFailure("No such speech interval. Use the recording clock.") }
            reference = min(duration, speech[speech.count - 1 - back].upperBound + 0.25)
        default: throw ReplayFailure("Unknown anchor.")
        }
        guard !video.isEmpty else { throw ReplayFailure("No usable video frames yet.") }
        let end = query.end ?? (reference - (query.ago ?? 0))
        let length = query.seconds ?? 6
        let count = query.count ?? 5
        guard end.isFinite, end >= first, end <= duration, (0.1...30.0).contains(length),
              (2...8).contains(count) else { throw ReplayFailure("Requested time or frame count is outside the replay window.") }
        let start = query.mode == "still" ? end : max(first, end - length)
        info["range"] = [start, end]
        switch query.mode {
        case "still", "motion":
            let targets = query.mode == "still" ? [end] : (0..<count).map {
                start + Double($0) / Double(count - 1) * (end - start)
            }
            var pictures = [String](), times = [Double]()
            for target in targets {
                guard let packets = video.last(where: { ($0.first?.time ?? .infinity) <= target }),
                      let i = packets.lastIndex(where: { $0.time <= target }),
                      times.last != packets[i].time else { continue }
                let pic = try ReplayMedia.decode(packets[...i], maxEdge: query.mode == "still" ? 1920 : 960)
                pictures.append(pic.base64EncodedString())
                times.append(packets[i].time)
            }
            guard !pictures.isEmpty else { throw ReplayFailure("No frames available in that interval.") }
            info["times"] = times
            info["images"] = pictures
        case "clip":
            guard end - start >= 0.05 else { throw ReplayFailure("The recording is too short.") }
            let audio = query.audio == true
            guard !audio || microphone else { throw ReplayFailure("This recording has no microphone track.") }
            let soundtrack = audio ? sounds[soundStart...].filter { $0.time < end && $0.end > start } : []
            if audio && soundtrack.isEmpty { throw ReplayFailure("No recorded microphone audio in this interval.") }
            guard let index = video.lastIndex(where: { ($0.first?.time ?? .infinity) <= start })
            else { throw ReplayFailure("No video at the start of this interval.") }
            let packets = video[index...].prefix { $0[0].time < end }.flatMap { $0 }.filter { $0.time < end }
            let url = folder.appendingPathComponent(UUID().uuidString + ".mp4")
            do {
                try ReplayMedia.render(packets, sounds: soundtrack, start: start, end: end, url: url)
                try export(url)
            } catch {
                try? FileManager.default.removeItem(at: url)
                throw error
            }
            info["clip"] = url.lastPathComponent
            info["audio"] = audio
            info["expires_in_seconds"] = 60
        default: throw ReplayFailure("Unknown replay mode.")
        }
        return info
    }
}
