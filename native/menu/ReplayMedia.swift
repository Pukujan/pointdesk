import AVFoundation
import VideoToolbox
import CoreImage
import ImageIO
import UniformTypeIdentifiers

enum ReplayMedia {
    static let context = CIContext(options: [.cacheIntermediates: false])
    private static let rgb = CGColorSpace(name: CGColorSpace.sRGB)!
    static func time(_ seconds: Double) -> CMTime { CMTime(seconds: seconds, preferredTimescale: 60000) }
    static var now: Double { CMClockGetTime(CMClockGetHostTimeClock()).seconds }

    // Keep the H.264 stream in RAM. The encoder is asynchronous and never waits
    // for an MCP request. A one-second GOP bounds random-access decode work.
    static func encoder(width: Int, height: Int) throws -> VTCompressionSession {
        var session: VTCompressionSession?
        let spec = [kVTVideoEncoderSpecification_EnableHardwareAcceleratedVideoEncoder: true] as CFDictionary
        let status = VTCompressionSessionCreate(allocator: nil, width: Int32(width), height: Int32(height),
            codecType: kCMVideoCodecType_H264, encoderSpecification: spec, imageBufferAttributes: nil,
            compressedDataAllocator: nil, outputCallback: nil, refcon: nil, compressionSessionOut: &session)
        guard status == noErr, let session else { throw ReplayFailure("Cannot start the video encoder.") }
        let options: [CFString: Any] = [
            kVTCompressionPropertyKey_RealTime: true,
            kVTCompressionPropertyKey_AllowFrameReordering: false,
            kVTCompressionPropertyKey_ExpectedFrameRate: 30,
            kVTCompressionPropertyKey_MaxKeyFrameInterval: 30,
            kVTCompressionPropertyKey_MaxKeyFrameIntervalDuration: 1.0,
            kVTCompressionPropertyKey_AverageBitRate: 3_000_000,
            kVTCompressionPropertyKey_ProfileLevel: kVTProfileLevel_H264_Main_AutoLevel
        ]
        guard VTSessionSetProperties(session, propertyDictionary: options as CFDictionary) == noErr,
              VTCompressionSessionPrepareToEncodeFrames(session) == noErr else {
            VTCompressionSessionInvalidate(session)
            throw ReplayFailure("Video encoding is unavailable.")
        }
        return session
    }

    static func encode(_ buffer: CVPixelBuffer, at seconds: Double, in session: VTCompressionSession,
                       output: @escaping (ReplayPacket?) -> Void) throws {
        let status = VTCompressionSessionEncodeFrame(session, imageBuffer: buffer,
            presentationTimeStamp: time(seconds), duration: CMTime(value: 1, timescale: 30),
            frameProperties: nil, infoFlagsOut: nil) { status, flags, sample in
                if status != noErr { output(nil); return }
                guard !flags.contains(.frameDropped), let sample else { return }
                output(ReplayPacket(sample: sample))
            }
        guard status == noErr else { throw ReplayFailure("Cannot encode the screen.") }
    }

    static func marked(_ pixels: CVPixelBuffer, ink: MarkerTrail, screen: CGRect, at tick: Double) throws -> Data {
        let source = CIImage(cvPixelBuffer: pixels)
        let width = source.extent.width, height = source.extent.height
        guard let image = context.createCGImage(source, from: source.extent),
              let canvas = CGContext(data: nil, width: Int(width), height: Int(height),
                 bitsPerComponent: 8, bytesPerRow: 0, space: rgb, bitmapInfo: CGImageAlphaInfo.noneSkipLast.rawValue)
        else { throw ReplayFailure("Unable to draw the mark.") }
        canvas.draw(image, in: source.extent)
        canvas.scaleBy(x: width / screen.width, y: height / screen.height)
        canvas.translateBy(x: -screen.minX, y: -screen.minY)
        ink.draw(in: canvas, clip: screen, at: tick)
        guard let marked = canvas.makeImage() else { throw ReplayFailure("Unable to preserve the mark.") }
        return try jpeg(CIImage(cgImage: marked), quality: 0.92)
    }

    static func jpeg(_ image: CIImage, quality: Double) throws -> Data {
        let qualityKey = CIImageRepresentationOption(rawValue: kCGImageDestinationLossyCompressionQuality as String)
        guard let jpeg = context.jpegRepresentation(of: image, colorSpace: rgb, options: [qualityKey: quality])
        else { throw ReplayFailure("JPEG encoding failed.") }
        return jpeg
    }

    static func decode(_ group: ArraySlice<ReplayPacket>, maxEdge: CGFloat) throws -> Data {
        guard let format = group.first?.sample.formatDescription, group.first?.sync == true else {
            throw ReplayFailure("Missing video keyframe.")
        }
        var session: VTDecompressionSession?
        let result = VTDecompressionSessionCreate(allocator: nil, formatDescription: format,
            decoderSpecification: nil, imageBufferAttributes: nil, outputCallback: nil, decompressionSessionOut: &session)
        guard result == noErr, let session else { throw ReplayFailure("Video decoder unavailable.") }
        defer { VTDecompressionSessionInvalidate(session) }
        var decoded: CVPixelBuffer?
        for i in group.indices {
            let flags: VTDecodeFrameFlags = i == group.index(before: group.endIndex) ? [] : [._DoNotOutputFrame]
            let status = VTDecompressionSessionDecodeFrame(session, sampleBuffer: group[i].sample,
                flags: flags, infoFlagsOut: nil) { code, _, pixels, _, _ in
                    if code == noErr, let pixels { decoded = pixels }
                }
            guard status == noErr else { throw ReplayFailure("Could not decode the selected video frame.") }
        }
        guard let decoded else { throw ReplayFailure("No image at the selected time.") }
        let image = CIImage(cvPixelBuffer: decoded)
        let ratio = min(1, maxEdge / max(image.extent.width, image.extent.height))
        return try jpeg(image.transformed(by: CGAffineTransform(scaleX: ratio, y: ratio)), quality: 0.86)
    }

    // Project timestamped mono samples onto the same movie clock, leaving true
    // gaps silent. The microphone is included only on an explicit audio request.
    static func soundtrack(_ blocks: [ReplaySound], start: Double, end: Double) throws -> CMSampleBuffer {
        let count = Int(((end - start) * 16000).rounded())
        var pcm = [Int16](repeating: 0, count: count)
        for block in blocks {
            let offset = Int(((block.time - start) * 16000).rounded())
            let lo = max(0, offset), hi = min(count, offset + block.pcm.count)
            if lo < hi { pcm.replaceSubrange(lo..<hi, with: block.pcm[(lo-offset)..<(hi-offset)]) }
        }
        var desc = AudioStreamBasicDescription(mSampleRate: 16000, mFormatID: kAudioFormatLinearPCM,
            mFormatFlags: kAudioFormatFlagIsSignedInteger | kAudioFormatFlagIsPacked, mBytesPerPacket: 2,
            mFramesPerPacket: 1, mBytesPerFrame: 2, mChannelsPerFrame: 1, mBitsPerChannel: 16, mReserved: 0)
        var format: CMAudioFormatDescription?
        var data: CMBlockBuffer?
        var sample: CMSampleBuffer?
        let size = count * 2
        guard CMAudioFormatDescriptionCreate(allocator: nil, asbd: &desc, layoutSize: 0,
            layout: nil, magicCookieSize: 0, magicCookie: nil, extensions: nil, formatDescriptionOut: &format) == noErr,
            let format, CMBlockBufferCreateWithMemoryBlock(allocator: nil, memoryBlock: nil, blockLength: size,
                blockAllocator: nil, customBlockSource: nil, offsetToData: 0, dataLength: size, flags: 0,
                blockBufferOut: &data) == noErr, let data,
            pcm.withUnsafeBytes({ CMBlockBufferReplaceDataBytes(with: $0.baseAddress!, blockBuffer: data,
                offsetIntoDestination: 0, dataLength: size) }) == noErr,
            CMAudioSampleBufferCreateReadyWithPacketDescriptions(allocator: nil, dataBuffer: data,
                formatDescription: format, sampleCount: count, presentationTimeStamp: time(start),
                packetDescriptions: nil, sampleBufferOut: &sample) == noErr, let sample
        else { throw ReplayFailure("Could not align the microphone track.") }
        return sample
    }

    // Pass through existing H.264 samples. The edit list starts playback at
    // the requested instant, with up to one hidden GOP of decoder pre-roll.
    static func render(_ packets: [ReplayPacket], sounds: [ReplaySound], start: Double, end: Double, url: URL) throws {
        guard let format = packets.first?.sample.formatDescription, packets.first?.sync == true else {
            throw ReplayFailure("Clip is missing its first keyframe.")
        }
        let movie = try AVAssetWriter(outputURL: url, fileType: .mp4)
        let video = AVAssetWriterInput(mediaType: .video, outputSettings: nil, sourceFormatHint: format)
        guard movie.canAdd(video) else { throw ReplayFailure("Unsupported video format.") }
        movie.add(video)
        var audio: AVAssetWriterInput?
        if !sounds.isEmpty {
            let input = AVAssetWriterInput(mediaType: .audio, outputSettings: [
                AVFormatIDKey: kAudioFormatMPEG4AAC, AVSampleRateKey: 16000, AVNumberOfChannelsKey: 1,
                AVEncoderBitRateKey: 48000])
            guard movie.canAdd(input) else { throw ReplayFailure("Unsupported microphone format.") }
            movie.add(input)
            audio = input
        }
        guard movie.startWriting() else { throw ReplayFailure("Could not start the clip.") }
        defer { if movie.status == .writing { movie.cancelWriting() } }
        movie.startSession(atSourceTime: time(start))
        if let audio {
            let sample = try soundtrack(sounds, start: start, end: end)
            guard audio.append(sample) else { throw ReplayFailure("Could not add microphone audio.") }
            audio.markAsFinished()
        }
        let deadline = now + 5
        for frame in packets {
            while !video.isReadyForMoreMediaData && movie.status == .writing && now < deadline {
                Thread.sleep(forTimeInterval: 0.002)
            }
            guard video.isReadyForMoreMediaData, video.append(frame.sample) else {
                throw ReplayFailure("Failed to copy video into the clip.")
            }
        }
        movie.endSession(atSourceTime: time(end))
        video.markAsFinished()
        let done = DispatchSemaphore(value: 0)
        movie.finishWriting { done.signal() }
        guard done.wait(timeout: .now() + 5) == .success, movie.status == .completed else {
            throw ReplayFailure("Failed to finalize the clip.")
        }
    }
}
