import Foundation

// Accumulate audio across callbacks, including non-integral conversions such as 44.1 to 16 kHz.
struct MonoPCM {
    private var phase = 0.0
    private var sum: Float = 0
    private var count = 0

    mutating func convert(_ input: UnsafeBufferPointer<Float>, rate: Double) -> [Int16] {
        guard rate.isFinite && rate >= 8000 else { return [] }
        var output = [Int16]()
        output.reserveCapacity(Int(Double(input.count) * 16000 / rate) + 1)
        for value in input {
            sum += value
            count += 1
            phase += 16000
            if phase >= rate {
                let level = sum / Float(count)
                let sample = Int16(min(1, max(-1, level)) * 32767)
                while phase >= rate {
                    output.append(sample)
                    phase -= rate
                }
                count = 0
                sum = 0
            }
        }
        return output
    }
}

// 16 kHz mono. Keep a short lead-in, then finish after 700 ms of quiet.
struct SpeechGate {
    enum Event {
        case begin, discard, preview(Data), turn(Data)
    }
    private var carry: [Int16] = []
    private var speech: [Int16] = []
    private var voiced = 0
    private var quiet = 0
    private var preview: Data?
    private var floor = 0.002
    private let block = 320
    var sustained = false

    mutating func feed(_ input: [Int16]) -> [Event] {
        carry.append(contentsOf: input)
        var offset = 0
        var events = [Event]()
        while offset + block <= carry.count {
            let chunk = carry[offset..<(offset+block)]
            offset += block
            let level = sqrt(chunk.reduce(0.0) { $0 + Double($1) * Double($1) } / Double(block)) / 32768
            let loud = level > min(0.036, max(0.007, floor * 3.5))
            speech.append(contentsOf: chunk)
            if voiced == 0 && !loud {
                floor = 0.94 * floor + 0.06 * level
                if speech.count > 12 * block { speech.removeFirst(block) }
                continue
            }
            if loud {
                preview = nil
                voiced += 1
                quiet = 0
                if voiced == 6 { sustained = false; events.append(.begin) }
                if voiced == 18 { sustained = true }
            } else {
                quiet += 1
                if quiet == 9 && voiced >= 6 {
                    let data = speech.withUnsafeBytes { Data($0) }
                    preview = data
                    events.append(.preview(data))
                }
            }
            if quiet >= 35 || speech.count >= 28 * 16000 {
                if voiced >= 6 {
                    events.append(.turn(preview ?? speech.withUnsafeBytes { Data($0) }))
                } else {
                    events.append(.discard)
                }
                preview = nil
                voiced = 0
                quiet = 0
                speech.removeAll(keepingCapacity: true)
            }
        }
        carry.removeFirst(offset)
        return events
    }
}
