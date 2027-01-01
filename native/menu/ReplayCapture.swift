import AppKit
import AVFoundation
import ScreenCaptureKit
import VideoToolbox

// A fresh output and encoder per run prevents an old callback from adding
// audio or frames after a pause, a restart, or a change of display.
private final class ReplayCapture: NSObject, SCStreamOutput, SCStreamDelegate, @unchecked Sendable {
    let queue = DispatchQueue(label: "local.pointdesk.replay.frames", qos: .userInitiated)
    let store: ReplayStore
    private let trace: ReplayTrace
    private let frame: CGRect
    private let encoder: VTCompressionSession
    private let failed: (ReplayCapture) -> Void
    private var active = false
    private var origin = 0.0
    private var began = 0.0
    private var latest: CVPixelBuffer?
    private var sent = -1.0
    private var timer: DispatchSourceTimer?

    init(store: ReplayStore, trace: ReplayTrace, frame: CGRect, width: Int, height: Int,
         failed: @escaping (ReplayCapture) -> Void) throws {
        self.store = store
        self.trace = trace
        self.frame = frame
        self.failed = failed
        encoder = try ReplayMedia.encoder(width: width, height: height)
    }

    func begin() {
        queue.sync {
            began = ReplayMedia.now
            origin = store.resume()
            active = true
            // ScreenCaptureKit doesn't send new pixels on an idle desktop.
            // Refresh a keyframe there so older frames can expire independently.
            let timer = DispatchSource.makeTimerSource(queue: queue)
            timer.schedule(deadline: .now() + 1, repeating: 0.5, leeway: .milliseconds(50))
            timer.setEventHandler { [weak self] in
                guard let self, self.active else { return }
                let now = ReplayMedia.now
                if !self.store.access.enabled {
                    self.failed(self)
                } else if self.trace.frames == 0 && now - self.began > 5 {
                    self.trace.event(.timeout)
                    self.failed(self)
                } else if let image = self.latest, now - self.origin - self.sent >= 0.98 {
                    self.encode(image, at: now - self.origin)
                }
            }
            self.timer = timer
            timer.resume()
        }
    }

    func stream(_ stream: SCStream, didStopWithError error: Error) {
        trace.event(.streamError, code: (error as NSError).code)
        failed(self)
    }

    func stream(_ stream: SCStream, didOutputSampleBuffer buffer: CMSampleBuffer, of type: SCStreamOutputType) {
        guard active, type == .screen, buffer.isValid,
              let info = CMSampleBufferGetSampleAttachmentsArray(buffer, createIfNecessary: false)
                as? [[SCStreamFrameInfo: Any]], let raw = info.first?[.status] as? Int,
              let status = SCFrameStatus(rawValue: raw) else { return }
        if status == .blank || status == .suspended || status == .stopped {
            trace.event(.streamError, code: raw)
            failed(self)
            return
        }
        guard status == .complete, let image = buffer.imageBuffer else { return }
        guard store.access.enabled else { failed(self); return }
        let now = ReplayMedia.now
        let stamp = (info.first?[.displayTime] as? UInt64).map { AVAudioTime.seconds(forHostTime: $0) }
            ?? buffer.presentationTimeStamp.seconds
        let host = stamp.isFinite && abs(stamp - now) < 1 ? min(stamp, now) : now
        latest = image
        encode(image, at: max(began, host) - origin)
    }

    private func encode(_ image: CVPixelBuffer, at time: Double) {
        guard time > sent else { return }
        sent = time
        do {
            try ReplayMedia.encode(image, at: time, in: encoder) { [weak self] packet in
                guard let self else { return }
                guard let packet else { self.failed(self); return }
                if self.store.append(packet) { self.trace.stored(packet.sample.totalSampleSize) }
            }
        } catch { failed(self) }
    }

    func sound(_ pcm: [Int16], at host: Double) {
        queue.async { [weak self] in
            guard let self, self.active, host >= self.began, self.store.access.enabled else { return }
            self.store.append(ReplaySound(time: host - self.origin, pcm: pcm))
        }
    }

    func mark(_ ink: MarkerTrail, at tick: Double) {
        let host = ReplayMedia.now
        queue.async { [weak self] in
            guard let self, self.active, self.store.access.enabled, let pixels = self.latest,
                  ink.bounds.intersects(self.frame),
                  let jpeg = try? ReplayMedia.marked(pixels, ink: ink, screen: self.frame, at: tick)
            else { return }
            self.store.mark(ReplayMark(time: host - self.origin, jpeg: jpeg))
        }
    }

    func finish() {
        queue.sync {
            active = false
            timer?.cancel()
            timer = nil
            latest = nil
            VTCompressionSessionCompleteFrames(encoder, untilPresentationTimeStamp: .invalid)
            VTCompressionSessionInvalidate(encoder)
        }
    }
}

@MainActor
final class ReplaySession {
    private let access = Access.shared
    private var store: ReplayStore?
    private var bridge: ReplayBridge?
    private var capture: ReplayCapture?
    private var stream: SCStream?
    private var mic: MicStream?
    private var choice: DisplayChoice?
    private var manualDisplay = false
    private var sharedDisplay: SCContentFilter?
    private var displayID: CGDirectDisplayID?
    private var generation = UUID()
    private var trace: ReplayTrace?
    private(set) var checking = false
    private(set) var needsAccess = false
    private(set) var phase: ReplayPhase = .off
    private(set) var elapsed = 0
    private(set) var microphone = false
    var changed: (() -> Void)?
    var problem: ((String) -> Void)?
    var checkedFrames: ((Int) -> Void)?

    func start(microphone: Bool, chooseDisplay: Bool = false, diagnostic: Bool = false) {
        guard phase == .off, access.enabled else { return }
        guard !diagnostic || (!microphone && !chooseDisplay) else { return }
        checking = diagnostic
        self.microphone = microphone
        manualDisplay = chooseDisplay
        displayID = NSScreen.screens.first { NSMouseInRect(NSEvent.mouseLocation, $0.frame, false) }
            .flatMap(Self.id)
        begin()
    }

    private static func id(_ screen: NSScreen) -> CGDirectDisplayID? {
        (screen.deviceDescription[NSDeviceDescriptionKey("NSScreenNumber")] as? NSNumber)?.uint32Value
    }

    func resume() {
        guard phase == .paused, access.enabled else { return }
        if store?.status().expired != false { discard(); return }
        begin()
    }

    private func begin() {
        generation = UUID()
        let token = generation
        needsAccess = false
        let trace = ReplayTrace(root: access.root, mic: microphone, manual: manualDisplay, diagnostic: checking)
        self.trace = trace
        trace.event(.start)
        phase = .starting
        changed?()
        if checking {
            // An opt-in installation check is never a shared replay. Bound
            // the run even if the stream stalls or a user cancels mid-start.
            DispatchQueue.main.asyncAfter(deadline: .now() + 4) { [weak self] in
                guard let self, token == self.generation, self.checking else { return }
                let passed = self.phase == .recording && trace.frames >= 2 && self.access.enabled
                trace.event(passed ? .checkPassed : .checkFailed)
                self.discard()
                if passed { self.checkedFrames?(trace.frames) }
                else { self.problem?("Screen check did not receive enough video frames.") }
            }
        }
        Task {
            do { try await connect(token) }
            catch {
                guard generation == token else { return }
                trace.event(error is CancellationError ? .cancelled : .failed, code: (error as NSError).code)
                if checking { trace.event(.checkFailed) }
                discard()
                if error is CancellationError { return }
                if Self.permissionError(error) {
                    needsAccess = true
                    problem?("Allow PointDesk in Screen Recording, then press Record again.")
                } else {
                    problem?((error as? ReplayFailure)?.errorDescription ?? "Screen recording failed (code \((error as NSError).code)).")
                }
            }
        }
    }

    private static func permissionError(_ error: Error) -> Bool {
        let failure = error as NSError
        return failure.domain == SCStreamErrorDomain && failure.code == SCStreamError.Code.userDeclined.rawValue
    }

    private func check(_ token: UUID) throws {
        guard token == generation, access.enabled else { throw CancellationError() }
    }

    private func selectedDisplay(_ token: UUID) async throws -> SCContentFilter {
        // Record is always the pointer display. Only a separate, explicit
        // one-time sharing command may present a content picker. Let the
        // actual ScreenCaptureKit request determine access to this app.
        if !manualDisplay {
            let content: SCShareableContent
            do {
                content = try await SCShareableContent.excludingDesktopWindows(false, onScreenWindowsOnly: true)
            } catch {
                try check(token)
                trace?.event(Self.permissionError(error) ? .accessDenied : .displayError, code: (error as NSError).code)
                throw error
            }
            try check(token)
            guard let display = content.displays.first(where: { $0.displayID == displayID }) else {
                trace?.event(.displayMissing)
                throw ReplayFailure("The selected display is unavailable.")
            }
            let controls = content.windows.filter {
                $0.owningApplication?.processID == ProcessInfo.processInfo.processIdentifier &&
                    $0.windowLayer == NSWindow.Level.statusBar.rawValue
            }
            return SCContentFilter(display: display, excludingWindows: controls)
        }
        if let sharedDisplay { return sharedDisplay }
        try check(token)
        let chooser = DisplayChoice()
        trace?.event(.picker)
        choice = chooser
        let filter = try await chooser.choose()
        try check(token)
        guard filter.style == .display else { throw ReplayFailure("Choose a display to record.") }
        if #available(macOS 15.2, *) {
            guard filter.includedDisplays.count == 1, let selected = filter.includedDisplays.first else {
                throw ReplayFailure("Choose one display to record.")
            }
            if store != nil && displayID != selected.displayID {
                throw ReplayFailure("The original display changed. Start a new recording.")
            }
            displayID = selected.displayID
        } else {
            let matches = NSScreen.screens.filter { $0.frame.size == filter.contentRect.size }
            guard matches.count == 1, let display = matches.first, Self.id(display) == displayID else {
                throw ReplayFailure("Couldn’t match this screen to the pointer display. Check Screen Recording in System Settings.")
            }
        }
        sharedDisplay = filter
        return filter
    }

    private func connect(_ token: UUID) async throws {
        try check(token)
        guard let trace else { throw CancellationError() }
        let filter = try await selectedDisplay(token)
        try check(token)
        trace.event(.display)
        if microphone {
            trace.event(.microphone)
            guard await AVCaptureDevice.requestAccess(for: .audio) else {
                throw ReplayFailure("Microphone access is unavailable. You can record the screen without a microphone.")
            }
            try check(token)
        }
        guard let screen = NSScreen.screens.first(where: { Self.id($0) == displayID }) else {
            throw ReplayFailure("The selected display is unavailable.")
        }
        let config = SCStreamConfiguration()
        let scale = min(CGFloat(filter.pointPixelScale), 1920 / max(screen.frame.width, screen.frame.height))
        config.width = max(2, Int(screen.frame.width * scale) / 2 * 2)
        config.height = max(2, Int(screen.frame.height * scale) / 2 * 2)
        config.pixelFormat = kCVPixelFormatType_32BGRA
        config.queueDepth = 5
        config.showsCursor = true
        config.capturesAudio = false
        config.minimumFrameInterval = CMTime(value: 1, timescale: 30)
        if store == nil {
            trace.event(.bridge)
            let storage = try ReplayStore(access: access, microphone: microphone, diagnostic: checking)
            let channel = ReplayBridge(storage)
            try channel.open()
            store = storage
            bridge = channel
        }
        guard let store, !store.status().expired else { throw ReplayFailure("This recording expired.") }
        trace.event(.encoder)
        let output = try ReplayCapture(store: store, trace: trace, frame: screen.frame, width: config.width, height: config.height) {
            [weak self] sender in
            DispatchQueue.main.async {
                guard let self, self.capture === sender else { return }
                trace.event(.failed)
                if self.checking { trace.event(.checkFailed) }
                self.discard()
                self.problem?("Screen capture ended. The recording has been cleared.")
            }
        }
        capture = output
        let stream = SCStream(filter: filter, configuration: config, delegate: output)
        try stream.addStreamOutput(output, type: .screen, sampleHandlerQueue: output.queue)
        self.stream = stream
        output.begin()
        trace.event(.streamStart)
        try await stream.startCapture()
        guard generation == token else {
            try? await stream.stopCapture()
            return
        }
        try check(token)
        trace.event(.streamReady)
        // ScreenCaptureKit can return before it delivers a single pixel.
        // Keep "Starting" visible until the timeline holds a real keyframe.
        while trace.frames == 0 {
            try await Task.sleep(nanoseconds: 25_000_000)
            try check(token)
        }
        if microphone {
            let input = MicStream()
            mic = input
            try input.startTimed { [weak output] pcm, time in output?.sound(pcm, at: time) }
        }
        phase = .recording
        trace.event(.recording)
        changed?()
    }

    func penUp(_ ink: MarkerTrail, at tick: Double) {
        guard phase == .recording, !checking, NSMouseInRect(NSEvent.mouseLocation,
              NSScreen.screens.first { Self.id($0) == displayID }?.frame ?? .zero, false) else { return }
        capture?.mark(ink, at: tick)
    }

    private func disconnect() {
        generation = UUID()
        mic?.stop()
        mic = nil
        let output = capture
        capture = nil
        stream?.stopCapture(completionHandler: nil)
        stream = nil
        output?.finish()
    }

    func pause(finish: Bool) {
        if checking { discard(); return }
        guard phase == .recording || (phase == .paused && finish) else { return }
        disconnect()
        store?.pause(finish: finish)
        trace?.event(finish ? .review : .pause)
        if finish { releaseChoice() }
        phase = finish ? .review : .paused
        changed?()
    }

    func tick() {
        guard phase != .off else { return }
        guard access.enabled else { discard(); return }
        guard let current = store?.status() else { return }
        if current.expired { discard() }
        else { elapsed = Int(current.elapsed) }
    }

    private func releaseChoice() {
        choice?.close()
        choice = nil
        sharedDisplay = nil
        manualDisplay = false
    }

    func discard() {
        guard phase != .off else { return }
        disconnect()
        releaseChoice()
        bridge?.stop()
        bridge = nil
        store = nil
        trace?.event(.discard)
        trace = nil
        checking = false
        displayID = nil
        microphone = false
        elapsed = 0
        phase = .off
        changed?()
    }
}
