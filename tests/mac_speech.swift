import Foundation

@main
enum TestSpeech {
    static func main() {
        for rate in [8000, 16000, 44100, 48000] {
            var converter = MonoPCM()
            var pcm = [Int16]()
            let signal = (0..<rate).map { Float(sin(Double($0) * 440 * .pi * 2 / Double(rate)) * 0.1) }
            for start in stride(from: 0, to: rate, by: 773) {
                let part = Array(signal[start..<min(start+773,rate)])
                pcm += part.withUnsafeBufferPointer { converter.convert($0, rate: Double(rate)) }
            }
            precondition(pcm.count == 16000)
            var gate = SpeechGate()
            let silence = [Int16](repeating: 0, count: 16000)
            precondition(gate.feed(silence).isEmpty)
            let first = gate.feed(pcm)
            guard first.count == 1, case .begin = first[0] else { fatalError("expected speech") }
            let end = gate.feed(silence)
            guard end.count == 2, case .preview(let early) = end[0], case .turn(let data) = end[1], early == data else { fatalError("missing speech") }
            precondition((44000...46000).contains(data.count))
            precondition(gate.feed([32767] + silence).count == 1)
            precondition(gate.feed(silence).isEmpty)
            let firstHalf = gate.feed(pcm + Array(silence.prefix(4800)))
            guard case .preview(let abandoned) = firstHalf.last else { fatalError("missing early pass") }
            let secondHalf = gate.feed(pcm + silence)
            guard case .turn(let complete) = secondHalf.last, complete != abandoned else {
                fatalError("resumed speech must replace provisional audio")
            }
            let long = gate.feed([Int16](repeating: 2000, count: 28 * 16000))
            guard long.count >= 2, case .turn(let limited) = long[1] else { fatalError("uncapped") }
            precondition(limited.count <= 28 * 32000)
        }
        print("Synthetic speech passed at four sample rates")
    }
}
