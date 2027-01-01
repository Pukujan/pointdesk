import Foundation
import AVFoundation
import Speech

enum LocalSpeech {
    static func installed() async -> Bool {
        #if compiler(>=6.2)
        if #available(macOS 26, *) {
            return await SpeechTranscriber.installedLocales.contains { $0.identifier.replacingOccurrences(of:"-",with:"_") == "en_US" }
                && SpeechTranscriber.isAvailable
        }
        #endif
        return false
    }

    // Take only the gated utterance from MicStream. No audio file, microphone
    // network stream or fallback to a remote speech service.
    static func transcribe(_ pcm: Data) async throws -> String {
        #if compiler(>=6.2)
        guard #available(macOS 26, *), !pcm.isEmpty, pcm.count <= 28 * 32000, pcm.count % 2 == 0,
              let format = AVAudioFormat(commonFormat:.pcmFormatInt16,sampleRate:16000,channels:1,interleaved:false),
              let buffer = AVAudioPCMBuffer(pcmFormat:format,frameCapacity:AVAudioFrameCount(pcm.count/2)),
              let target = buffer.int16ChannelData?[0] else {throw CocoaError(.featureUnsupported)}
        buffer.frameLength = buffer.frameCapacity
        _ = pcm.copyBytes(to:UnsafeMutableBufferPointer(start:target,count:pcm.count/2))
        let module = SpeechTranscriber(locale:Locale(identifier:"en_US"),preset:.transcription)
        let analyzer = SpeechAnalyzer(modules:[module])
        let sequence = AsyncStream<AnalyzerInput> { c in
            c.yield(AnalyzerInput(buffer:buffer))
            c.finish()
        }
        let read = Task {
            var transcript = ""
            for try await result in module.results where result.isFinal {
                transcript += String(result.text.characters)
            }
            return transcript.trimmingCharacters(in:.whitespacesAndNewlines)
        }
        return try await withTaskCancellationHandler {
            do {
                try Task.checkCancellation()
                if let end = try await analyzer.analyzeSequence(sequence) {
                    try await analyzer.finalizeAndFinish(through:end)
                } else {await analyzer.cancelAndFinishNow()}
                return try await read.value
            } catch {read.cancel(); await analyzer.cancelAndFinishNow(); throw error}
        } onCancel: {read.cancel();Task {await analyzer.cancelAndFinishNow()} }
        #else
        throw CocoaError(.featureUnsupported)
        #endif
    }
    static func acknowledgement(_ text:String) -> Bool {
        let clean=text.lowercased().trimmingCharacters(in:.punctuationCharacters.union(.whitespacesAndNewlines))
        return ["yeah","yep","uh-huh","mm-hmm","mhm","okay","ok","right","sure","cool","nice"].contains(clean)
    }
}
