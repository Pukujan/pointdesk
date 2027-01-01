import AppKit
import AVFoundation

// Capture, conversion and reading the child process run outside the UI actor.
protocol LiveAudioInput: AnyObject {
    func start(_ push: @escaping ([Int16]) -> Void) throws
    func stop()
}

final class MicStream: LiveAudioInput {
    private static let source = AudioSource()
    private let token = UUID()
    func start(_ push: @escaping ([Int16]) -> Void) throws {
        try startTimed { pcm, _ in push(pcm) }
    }
    func startTimed(_ push: @escaping ([Int16], Double) -> Void) throws {
        try Self.source.attach(token, push)
    }
    func stop() { Self.source.detach(token) }
}

// A narrated recording and Live have independent consent and lifetimes.
// Only one input node and one sample converter touch the hardware. Owners
// attach/detach on the main thread. Never call a consumer under the lock.
final class AudioSource {
    typealias Sink = ([Int16], Double) -> Void
    private let lock = NSLock()
    private var sinks: [UUID:Sink] = [:]
    private var engine: AVAudioEngine?
    func publish(_ samples:[Int16], at host:Double) {
        let callbacks = lock.withLock { Array(sinks.values) }
        for send in callbacks { send(samples, host) }
    }
    func attach(_ id:UUID, _ push:@escaping Sink) throws {
        let first = lock.withLock {
            let empty = sinks.isEmpty
            sinks[id] = push
            return empty
        }
        guard first else {return}
        do { try open() }
        catch { detach(id); throw error }
    }
    func detach(_ id:UUID) {
        let last = lock.withLock { sinks.removeValue(forKey:id) != nil && sinks.isEmpty }
        if last, let current=engine {
            current.inputNode.removeTap(onBus:0)
            current.stop()
            engine=nil
        }
    }
    private func open() throws {
        let engine=AVAudioEngine()
        var converter=MonoPCM()
        let input = engine.inputNode
        let format = input.outputFormat(forBus: 0)
        guard format.sampleRate >= 8000, format.channelCount >= 1,
              format.commonFormat == .pcmFormatFloat32, !format.isInterleaved else {
            throw CocoaError(.featureUnsupported)
        }
        let rate = format.sampleRate
        input.installTap(onBus: 0, bufferSize: 1024, format: format) { [weak self] buffer, stamp in
            guard let self, let channel = buffer.floatChannelData?[0] else { return }
            let data = UnsafeBufferPointer(start: channel, count: Int(buffer.frameLength))
            let host = stamp.isHostTimeValid ? AVAudioTime.seconds(forHostTime: stamp.hostTime)
                : AVAudioTime.seconds(forHostTime: mach_absolute_time()) - Double(buffer.frameLength) / rate
            self.publish(converter.convert(data, rate: rate), at:host)
        }
        self.engine = engine
        engine.prepare()
        try engine.start()
    }
}

final class LivePipe: @unchecked Sendable {
    private let process = Process()
    private let input = Pipe()
    private let output = Pipe()
    private let writer = DispatchQueue(label: "local.pointdesk.live.stdin")

    func start(program: URL, arguments: [String], receive: @escaping ([String: Any]) -> Void) throws {
        process.executableURL = program
        process.arguments = arguments
        process.standardInput = input
        process.standardOutput = output
        process.standardError = FileHandle.nullDevice
        // A closed pipe must never terminate the menu app.
        _ = fcntl(input.fileHandleForWriting.fileDescriptor, F_SETNOSIGPIPE, 1)
        try process.run()
        let stream = output.fileHandleForReading
        DispatchQueue.global(qos: .userInitiated).async {
            var buffer = Data()
            while true {
                let part = stream.availableData
                if part.isEmpty { break }
                buffer.append(part)
                while let end = buffer.firstIndex(of: 10) {
                    let line = buffer[..<end]
                    if let event = try? JSONSerialization.jsonObject(with: line) as? [String: Any] {
                        receive(event)
                    }
                    buffer.removeSubrange(...end)
                }
            }
            receive(["event": "exit"])
        }
    }

    func send(_ message: [String: Any]) {
        guard var data = try? JSONSerialization.data(withJSONObject: message) else { return }
        data.append(10)
        let bytes = data
        writer.async { [input] in try? input.fileHandleForWriting.write(contentsOf: bytes) }
    }

    func stop() {
        writer.async { [input] in try? input.fileHandleForWriting.close() }
        if process.isRunning {
            process.terminate()
            DispatchQueue.global().asyncAfter(deadline: .now() + 2) { [process] in
                if process.isRunning { kill(process.processIdentifier, SIGKILL) }
            }
        }
    }
}

@MainActor
final class LiveSession: NSObject, AVAudioPlayerDelegate {
    static let voices = [("us-f", "American · Female"), ("us-m", "American · Male"),
                         ("uk-f", "British · Female"), ("uk-m", "British · Male"), ("", "Text replies")]
    var changed: (() -> Void)?
    private(set) var active = false
    private(set) var status = ""
    private(set) var heard = ""
    private(set) var reply = ""
    private(set) var notice = ""
    private(set) var coding = ""
    private(set) var working = false
    private(set) var accepting = false
    private(set) var micOn = false
    private var ready = false
    private var pipe: LivePipe?
    private var mic: LiveAudioInput?
    private var wantsMic = false
    private let requestMic: () async -> Bool
    private let createMic: () -> LiveAudioInput

    init(requestMic: @escaping () async -> Bool = { await AVCaptureDevice.requestAccess(for: .audio) },
         createMic: @escaping () -> LiveAudioInput = { MicStream() }) {
        self.requestMic = requestMic
        self.createMic = createMic
        super.init()
    }
    private var gate = SpeechGate()
    private var timer: Timer?
    private var inFlight = false
    private var playing: AVAudioPlayer?
    private var done = false
    private var rearm = UUID()
    var speaking: Bool { playing != nil }
    var project: URL? { didSet { changed?() } }
    var voice = "us-f" { didSet { if voice.isEmpty { silence() }; changed?() } }

    private(set) var quick = false
    private(set) var modelName = ""
    private(set) var usesPlan = false
    private(set) var review = ""
    private(set) var pendingAction: String? { didSet { if pendingAction==nil {review=""} } }
    private(set) var sessions: [[String:Any]] = []
    private(set) var memories: [String] = []
    private(set) var currentSession: String?
    private(set) var busy = false
    private var utterance = UUID()
    private var recognition: Task<String,Error>?
    private var preview: Data?
    private var holding = false
    private var hearingApp = ""
    var frontApp: String {NSWorkspace.shared.frontmostApplication?.bundleIdentifier ?? ""}

    func startQuick(withMic:Bool) {
        guard !active, Access.shared.enabled else {return}
        guard let node=AssistantRuntime.node else {
            fail("Quick tasks needs Node.js 20.11 or later. MCP is still available.");return
        }
        quick=true
        active=true
        wantsMic=withMic
        notice=""
        let child=LivePipe()
        pipe=child
        setStatus("Starting")
        do {
            try child.start(program:node,arguments:[AssistantRuntime.worker.path,"live",AssistantRuntime.archive.path]) {
                [weak self,weak child] e in
                DispatchQueue.main.async {
                    guard let self,let child,self.pipe === child else {return}
                    self.receive(e)
                }
            }
        } catch {fail("Couldn’t start Quick tasks.");return}
    }

    // A bad or expired profile should never trigger a microphone prompt.
    // Wait for the Live worker to validate the selected connection first.
    private func armVoice() {
        guard wantsMic, let child=pipe else {return}
        wantsMic=false
        Task { [weak self,weak child] in
            let available=await LocalSpeech.installed()
            guard let self,let child,self.pipe === child,Access.shared.enabled else {return}
            guard available else {
                self.notice="English transcription isn’t installed on this Mac. Type below."
                self.setStatus("Keyboard");return
            }
            let consent=await self.requestMic()
            guard self.pipe === child,Access.shared.enabled else {return}
            if consent {self.connectMicrophone()}
            else {
                self.notice="Microphone access is off. Check PointDesk in System Settings → Privacy & Security → Microphone, or type below."
                self.setStatus("Keyboard")
            }
        }
    }

    private func invalidateAudio() {
        utterance=UUID()
        recognition?.cancel()
        recognition=nil
        preview=nil
        holding=false
        gate=SpeechGate()
    }
    func interrupt() {
        invalidateAudio()
        pipe?.send(["op":"cancel"])
        busy=false
        pendingAction=nil
        setStatus("Stopped")
    }
    func approve() {
        guard let id=pendingAction, status == "Review", !holding, !busy else {return}
        pendingAction=nil
        pipe?.send(["op":"approve","id":id,"app":frontApp])
    }
    func history(_ op:String, id:String="") {
        invalidateAudio()
        pendingAction=nil
        pipe?.send(["op":op,"id":id,"note":id])
    }
    private func quickText(_ text:String, app:String) {
        guard Access.shared.enabled, ready else {return}
        pendingAction=nil
        notice=""
        busy=true
        setStatus("Thinking")
        pipe?.send(["op":"turn","app":app,"text":text])
    }
    // Audio remains live while the provider is thinking, streaming or acting.
    // Hold input on onset. Only a final transcript can start another task.
    func consumeSpeech(_ samples:[Int16]) {
        guard active,ready,quick,Access.shared.enabled else {return}
        let events=gate.feed(samples)
        for event in events {
            switch event {
            case .begin:
                utterance=UUID()
                recognition?.cancel()
                recognition=nil
                preview=nil
                hearingApp=frontApp
                holding=busy || pendingAction != nil
                if holding { pipe?.send(["op":"hold"]) }
                setStatus("Hearing")
            case .preview(let pcm):
                recognition?.cancel()
                preview=pcm
                recognition=Task {try await LocalSpeech.transcribe(pcm)}
            case .turn(let pcm):
                let current=utterance
                let brief = !gate.sustained
                let task:Task<String,Error>
                if let recognition,preview==pcm {task=recognition}
                else {task=Task {try await LocalSpeech.transcribe(pcm)}}
                setStatus("Hearing")
                Task { [weak self] in
                    let text=(try? await task.value) ?? ""
                    guard let self,current == self.utterance,self.quick else {return}
                    self.recognition=nil
                    self.preview=nil
                    if self.holding && brief && LocalSpeech.acknowledgement(text) {
                        self.pipe?.send(["op":"resume"])
                        self.setStatus(self.pendingAction != nil ? "Review" : (self.busy ? "Working" : "Listening"))
                    } else if text.isEmpty {
                        self.interrupt()
                        self.notice="I couldn’t hear that clearly. Please try again."
                        self.changed?()
                    } else {self.quickText(text,app:self.hearingApp)}
                    self.holding=false
                }
            case .discard: break
            }
        }
        if holding && gate.sustained {
            holding=false
            pipe?.send(["op":"cancel"])
        }
    }
    private func quickEvent(_ event:[String:Any], _ text:String) {
        switch event["event"] as? String {
        case "ready":
            modelName = event["name"] as? String ?? ""
            usesPlan = event["plan"] as? Bool == true
            ready=true
            accepting=true
            status=wantsMic ? "Starting mic" : "Ready"
            armVoice()
        case "sessions":
            sessions=event["chats"] as? [[String:Any]] ?? []
            memories=event["notes"] as? [String] ?? []
            currentSession=event["current"] as? String
        case "restore":
            heard=event["user"] as? String ?? ""
            reply=event["answer"] as? String ?? ""
            busy=false
            if micOn { status="Listening" }
            else if status != "Starting mic" && status != "Keyboard" { status="Ready" }
        case "start":
            busy=true
            heard=text
            reply=""
            notice=""
            status="Working"
        case "status":status=text
        case "delta":reply+=text;status="Replying"
        case "reply":reply=text
        case "progress":reply=text;status="Acting"
        case "proposal":
            review=event["review"] as? String ?? ""
            pendingAction=event["id"] as? String
            reply=review.isEmpty ? "Run this command? " + text : text
        case "error":notice=text;pendingAction=nil
        case "done":
            busy=false
            status=pendingAction != nil ? "Review" : (micOn ? "Listening" : "Ready")
        case "stopped":busy=false;pendingAction=nil;notice=text;status="Stopped"
        case "failed":fail(text);return
        case "exit":fail("Quick tasks disconnected. Reopen setup to check your connection.");return
        default:return
        }
        changed?()
    }


    func start(withMic: Bool) {
        guard !active, Access.shared.enabled else { return }
        let root = Access.shared.root
        let program = root.appendingPathComponent("live/venv/bin/python")
        let archive = AssistantRuntime.archive
        let files = FileManager.default
        guard files.isExecutableFile(atPath: program.path), files.fileExists(atPath: archive.path),
              files.fileExists(atPath: root.appendingPathComponent("live/model/model.safetensors").path) else {
            fail("Live needs the local model and matching PointDesk runtime. See the Live setup in the README.")
            return
        }
        heard = ""
        reply = ""
        notice = ""
        coding = ""
        working = false
        active = true
        setStatus("Starting")
        let child = LivePipe()
        pipe = child
        do {
            try child.start(program: program, arguments: ["-I", "-u", archive.path, "live", "--workspace"]) {
                [weak self, weak child] event in
                DispatchQueue.main.async {
                    guard let self, let child, self.pipe === child else { return }
                    self.receive(event)
                }
            }
        } catch {
            fail("Couldn’t start the local model.")
            return
        }
        if withMic {
            AVCaptureDevice.requestAccess(for: .audio) { [weak self, weak child] allowed in
                DispatchQueue.main.async {
                    guard let self, let child, self.pipe === child else { return }
                    if allowed {
                        self.connectMicrophone()
                    } else {
                        self.notice = "Mic unavailable. Type a request here."
                        self.changed?()
                    }
                }
            }
        }
    }

    private func connectMicrophone() {
        let stream: LiveAudioInput = quick ? createMic() : MicStream()
        do {
            try stream.start { [weak self, weak stream] samples in
                DispatchQueue.main.async {
                    guard let self, let stream, self.mic === stream, self.accepting else { return }
                    if self.quick {self.consumeSpeech(samples); return}
                    for event in self.gate.feed(samples) {
                        if !self.accepting { break }
                        switch event {
                        case .begin: self.setStatus("Hearing")
                        case .discard: self.setStatus("Listening")
                        case .preview(let pcm):
                            self.pipe?.send(["op": "preview", "audio": pcm.base64EncodedString()])
                        case .turn(let pcm): self.turn(["audio": pcm.base64EncodedString()])
                        }
                    }
                }
            }
            mic = stream
            micOn = true
            if accepting { setStatus("Listening") }
        } catch {
            stream.stop()
            notice = "Couldn’t start the microphone. Check your Mac’s sound input or type below."
            status = "Keyboard"
        }
        changed?()
    }

    func stop() {
        invalidateAudio()
        quick=false
        busy=false
        usesPlan=false
        modelName=""
        currentSession=nil
        memories=[]
        sessions=[]
        pendingAction=nil
        active = false
        ready = false
        accepting = false
        done = false
        rearm = UUID()
        timer?.invalidate()
        timer = nil
        inFlight = false
        mic?.stop()
        mic = nil
        micOn = false
        wantsMic = false
        gate = SpeechGate()
        playing?.stop()
        playing = nil
        let child = pipe
        pipe = nil
        child?.stop()
        heard = ""
        reply = ""
        notice = ""
        coding = ""
        working = false
        setStatus("")
    }

    private func setStatus(_ text: String) {
        status = text
        changed?()
    }

    private func fail(_ message: String) {
        stop()
        notice = message
        changed?()
    }

    func clear() {
        guard accepting else { return }
        heard = ""
        reply = ""
        if !working { coding = "" }
        pipe?.send(["op": "clear"])
        changed?()
    }

    func cancelCoding() { pipe?.send(["op": "cancel"]) }

    func submit(_ text: String) {
        let request = text.trimmingCharacters(in: .whitespacesAndNewlines)
        if !request.isEmpty {
            if quick {invalidateAudio();quickText(request,app:frontApp)}
            else {turn(["text":request])}
        }
    }

    private func turn(_ fields: [String: Any]) {
        guard accepting, Access.shared.enabled else { return }
        accepting = false
        gate = SpeechGate()
        done = false
        heard = fields["text"] as? String ?? ""
        reply = ""
        notice = ""
        setStatus("Thinking")
        var request = fields
        request["voice"] = voice
        request["op"] = "turn"
        if let project { request["project"] = project.path }
        pipe?.send(request)
    }

    private func sample() {
        guard accepting, !inFlight, Access.shared.enabled else { return }
        inFlight = true
        pipe?.send(["op": "sample"])
    }

    private func listen() {
        guard ready, active, playing == nil else { return }
        accepting = true
        gate = SpeechGate()
        setStatus(micOn ? "Listening" : "Live")
        sample()
    }

    func silence() {
        guard playing != nil else { return }
        playing?.stop()
        playing = nil
        if done { afterPlayback() }
    }

    private func afterPlayback() {
        let id = UUID()
        rearm = id
        DispatchQueue.main.asyncAfter(deadline: .now() + 0.32) { [weak self] in
            guard let self, self.rearm == id else { return }
            self.listen()
        }
    }

    nonisolated func audioPlayerDidFinishPlaying(_ player: AVAudioPlayer, successfully flag: Bool) {
        let id = ObjectIdentifier(player)
        DispatchQueue.main.async { [weak self] in
            guard let self, let playing = self.playing, ObjectIdentifier(playing) == id else { return }
            self.silence()
        }
    }

    private func receive(_ event: [String: Any]) {
        guard active else { return }
        let value = event["text"] as? String ?? ""
        if quick {quickEvent(event,value);return}
        switch event["event"] as? String {
        case "ready":
            ready = true
            listen()
            let ticker = Timer(timeInterval: 0.5, repeats: true) { [weak self] _ in
                MainActor.assumeIsolated { self?.sample() }
            }
            timer = ticker
            RunLoop.main.add(ticker, forMode: .common)
        case "sampled":
            inFlight = false
            if !value.isEmpty && value.contains("recording") {
                fail("Screen access is unavailable. Check PointDesk under Screen & System Audio Recording.")
            }
            return
        case "status": setStatus(value)
        case "heard": heard = value
        case "reply": reply = value
        case "notice", "error": notice = value
        case "coding":
            working = event["busy"] as? Bool ?? false
            coding = value
            if !working { reply = "Codex · " + value }
        case "speech":
            guard !voice.isEmpty, let b64 = event["audio"] as? String,
                  let data = Data(base64Encoded: b64), let player = try? AVAudioPlayer(data: data) else { return }
            player.delegate = self
            playing = player
            if player.play() { setStatus("Speaking") }
            else { playing = nil; notice = "Couldn’t play the voice reply." }
        case "done":
            done = true
            if playing == nil { listen() }
        case "failed": fail(value)
        case "exit": fail("The local Live process ended. On Demand is still available.")
        default: return
        }
        changed?()
    }
}
