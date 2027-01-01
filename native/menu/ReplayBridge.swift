import Foundation
import Darwin

// The companion owns the clock, video and microphone. Clients can request a
// bounded read but cannot turn recording on, change display, or enable audio.
final class ReplayStore: @unchecked Sendable {
    let access: Access
    let microphone: Bool
    private let diagnostic: Bool
    let folder: URL
    private let lock = NSLock()
    private var index = ReplayTimeline()
    private var state = "starting"
    private var epoch: Double?
    private var elapsed = 0.0
    private var exports: [URL] = []
    private var revision = 0
    private var lastStop: Double?
    private let clock: () -> Double
    static let retention = 300.0

    init(access: Access, microphone: Bool, diagnostic: Bool = false,
         clock: @escaping () -> Double = { ReplayMedia.now }) throws {
        self.diagnostic = diagnostic
        self.access = access
        self.microphone = microphone
        self.clock = clock
        folder = access.root.appendingPathComponent("replay", isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true,
                                               attributes: [.posixPermissions: 0o700])
        var st = stat()
        guard lstat(folder.path, &st) == 0, st.st_uid == geteuid(),
              st.st_mode & S_IFMT == S_IFDIR, st.st_mode & 0o077 == 0 else {
            throw ReplayFailure("Replay needs a private local directory.")
        }
    }

    private var duration: Double { elapsed + (epoch.map { max(0, clock() - $0) } ?? 0) }

    @discardableResult func resume() -> Double {
        lock.withLock {
            let start = clock()
            epoch = start
            lastStop = nil
            state = "starting"
            return start - elapsed
        }
    }

    func pause(finish: Bool) {
        lock.withLock {
            elapsed = duration
            epoch = nil
            state = finish ? "review" : "paused"
            lastStop = clock()
            index.pause()
        }
    }

    @discardableResult func append(_ packet: ReplayPacket) -> Bool {
        lock.withLock {
            guard (state == "starting" && epoch != nil) || state == "recording",
                  index.append(packet) else { return false }
            state = "recording"
            return true
        }
    }
    func append(_ audio: ReplaySound) {
        lock.withLock { if state == "recording" && microphone { index.append(audio) } }
    }
    func mark(_ mark: ReplayMark) {
        lock.withLock { if state != "off" { index.mark(mark) } }
    }

    func status() -> (elapsed: Double, expired: Bool) {
        lock.withLock {
            let seconds = duration
            index.prune(at: seconds)
            return (seconds, lastStop.map { clock() - $0 >= Self.retention } ?? false)
        }
    }

    func clear() {
        lock.withLock {
            revision += 1
            index = ReplayTimeline()
            state = "off"
            epoch = nil
            for url in exports { try? FileManager.default.removeItem(at: url) }
            exports.removeAll()
        }
    }

    private func register(_ url: URL, session: Int) throws {
        try lock.withLock {
            guard state != "off", session == revision, access.enabled else { throw ReplayFailure("Replay stopped.") }
            try FileManager.default.setAttributes([.posixPermissions: 0o600], ofItemAtPath: url.path)
            if exports.count >= 3 { try? FileManager.default.removeItem(at: exports.removeFirst()) }
            exports.append(url)
        }
        DispatchQueue.global().asyncAfter(deadline: .now() + 60) { [weak self] in
            try? FileManager.default.removeItem(at: url)
            guard let self else { return }
            self.lock.withLock { self.exports.removeAll { $0 == url } }
        }
    }

    func response(_ body: Data) throws -> Data {
        guard !diagnostic else { throw ReplayFailure("Recording check is private.") }
        let query = try JSONDecoder().decode(ReplayQuery.self, from: body)
        let (history, time, phase, session) = try lock.withLock { () throws -> (ReplayTimeline, Double, String, Int) in
            guard state != "off", access.enabled,
                  lastStop.map({clock() - $0 < Self.retention}) ?? true else { throw ReplayFailure("Replay unavailable.") }
            let now = duration
            index.prune(at: now)
            return (index, now, state, revision)
        }
        let result = try history.reply(query, duration: time, state: phase, microphone: microphone,
            export: { try self.register($0, session: session) }, folder: folder)
        let data = try JSONSerialization.data(withJSONObject: result, options: [.withoutEscapingSlashes])
        guard access.enabled, lock.withLock({ session == revision }) else { throw ReplayFailure("Replay stopped.") }
        return data
    }
}

// Private Unix socket, no TCP. One short JSON request per connection. Keep all
// file and media work off the menu thread and reject a second owner.
final class ReplayBridge {
    private let store: ReplayStore
    private let path: String
    private var listener: DispatchSourceRead?
    private let queue = DispatchQueue(label: "local.pointdesk.replay.ipc", qos: .userInitiated)

    init(_ store: ReplayStore) {
        self.store = store
        path = store.folder.appendingPathComponent("agent.sock").path
    }

    func open() throws {
        var address = sockaddr_un()
        let bytes = path.utf8CString
        let len = socklen_t(MemoryLayout<sockaddr_un>.size)
        guard bytes.count <= MemoryLayout.size(ofValue: address.sun_path) else {
            throw ReplayFailure("PointDesk socket path is too long.")
        }
        address.sun_family = sa_family_t(AF_UNIX)
        address.sun_len = UInt8(len)
        withUnsafeMutableBytes(of: &address.sun_path) { buffer in buffer.copyBytes(from: bytes.map { UInt8(bitPattern: $0) }) }
        let fd = socket(AF_UNIX, SOCK_STREAM, 0)
        let owner = Darwin.open(store.folder.appendingPathComponent("owner.lock").path,
                                O_RDWR | O_CREAT | O_NOFOLLOW | O_CLOEXEC, 0o600)
        guard fd >= 0, owner >= 0, flock(owner, LOCK_EX | LOCK_NB) == 0 else {
            if fd >= 0 { close(fd) }
            if owner >= 0 { close(owner) }
            throw ReplayFailure("Another PointDesk recording is open.")
        }
        _ = fcntl(fd, F_SETFD, FD_CLOEXEC)
        unlink(path)
        let bound = withUnsafePointer(to: &address) {
            $0.withMemoryRebound(to: sockaddr.self, capacity: 1) { bind(fd, $0, len) }
        }
        guard bound == 0, chmod(path, 0o600) == 0, listen(fd, 4) == 0, fcntl(fd, F_SETFL, O_NONBLOCK) == 0 else {
            unlink(path)
            close(fd)
            close(owner)
            throw ReplayFailure("Could not connect local replay.")
        }
        // Clean up temporary exports left by an abnormal app exit.
        let fs = FileManager.default
        for url in (try? fs.contentsOfDirectory(at: store.folder, includingPropertiesForKeys: nil)) ?? []
            where url.pathExtension == "mp4" && UUID(uuidString: url.deletingPathExtension().lastPathComponent) != nil {
            try? fs.removeItem(at: url)
        }
        let source = DispatchSource.makeReadSource(fileDescriptor: fd, queue: queue)
        source.setEventHandler { [weak self] in
            guard let self else { return }
            let client = accept(fd, nil, nil)
            if client >= 0 { self.serve(client) }
        }
        source.setCancelHandler { [path] in
            unlink(path)
            close(fd)
            close(owner)
        }
        listener = source
        source.resume()
    }

    private func serve(_ fd: Int32) {
        defer { close(fd) }
        var uid: uid_t = 0, gid: gid_t = 0
        guard getpeereid(fd, &uid, &gid) == 0, uid == geteuid(), store.access.enabled else { return }
        var noSignal: Int32 = 1
        var timeout = timeval(tv_sec: 2, tv_usec: 0)
        _ = fcntl(fd, F_SETFD, FD_CLOEXEC)
        _ = fcntl(fd, F_SETFL, 0)
        _ = setsockopt(fd, SOL_SOCKET, SO_NOSIGPIPE, &noSignal, socklen_t(MemoryLayout<Int32>.size))
        for opt in [SO_RCVTIMEO, SO_SNDTIMEO] {
            _ = setsockopt(fd, SOL_SOCKET, opt, &timeout, socklen_t(MemoryLayout<timeval>.size))
        }
        var body = Data(), bytes = [UInt8](repeating: 0, count: 1024)
        while body.count < 2048 {
            let size = recv(fd, &bytes, bytes.count, 0)
            guard size > 0 else { return }
            body.append(contentsOf: bytes.prefix(size))
            if body.last == 10 { break }
        }
        guard body.count <= 2048, body.last == 10 else { return }
        let data: Data
        do { data = try store.response(body) }
        catch {
            let message = (error as? ReplayFailure)?.errorDescription ?? "Unable to read that part of the recording."
            guard let failure = try? JSONSerialization.data(withJSONObject: ["error": message]) else { return }
            data = failure
        }
        data.withUnsafeBytes { buffer in
            var pos = 0
            while pos < buffer.count && store.access.enabled && listener?.isCancelled == false {
                let sent = send(fd, buffer.baseAddress!.advanced(by: pos), buffer.count-pos, 0)
                guard sent > 0 else { break }
                pos += sent
            }
        }
    }

    func stop() {
        store.clear()
        listener?.cancel()
    }

    deinit { listener?.cancel() }
}
