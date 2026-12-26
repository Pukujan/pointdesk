import Foundation
import Darwin

struct Connection: Codable, Equatable {
    let pid: Int32
    let client, mode, activity: String
    let updated: TimeInterval
    let last: String
    let lastAt: TimeInterval

    var name: String {
        let value = client.lowercased()
        if value.contains("codex") { return "Codex" }
        if value.contains("antigravity") { return "Antigravity" }
        if value.contains("deepseek") { return "DeepSeek Harness" }
        return String(client.prefix(34))
    }
}

struct AccessState: Equatable {
    let enabled: Bool
    let paused: Bool
    let sessions: [Connection]
    var recent: String = ""

    var caption: String {
        if !enabled { return "Stopped" }
        switch recent {
        case "capture": return "Snapshot"
        case "inspect": return "Inspect"
        case "control": return "Control"
        default:
            if paused { return "View only" }
            return sessions.isEmpty ? "Ready" : "On · \(sessions.count)"
        }
    }

    var detail: String {
        if !enabled { return "Agent access stopped" }
        if paused { return "On · Input paused" }
        if sessions.isEmpty { return "On · Waiting for an agent" }
        return "On · \(sessions.count) connection\(sessions.count == 1 ? "" : "s")"
    }
}

struct Access {
    let root: URL
    static let shared = Access(root: FileManager.default.homeDirectoryForCurrentUser.appendingPathComponent(".pointdesk"))
    private var disabled: URL { root.appendingPathComponent("disabled") }
    private var paused: URL { root.appendingPathComponent("paused") }
    var enabled: Bool { !FileManager.default.fileExists(atPath: disabled.path) }

    // A PID can be reused after a client crashes. Only accept records
    // produced during the current process lifetime.
    private func matches(_ connection: Connection) -> Bool {
        var info = kinfo_proc()
        var bytes = MemoryLayout<kinfo_proc>.size
        var mib = [CTL_KERN, KERN_PROC, KERN_PROC_PID, connection.pid]
        guard sysctl(&mib, 4, &info, &bytes, nil, 0) == 0, bytes > 0 else { return false }
        return Double(info.kp_proc.p_starttime.tv_sec) <= connection.updated + 1
    }

    func read(now: TimeInterval = Date().timeIntervalSince1970) -> AccessState {
        let fm = FileManager.default
        let urls = (try? fm.contentsOfDirectory(at: root.appendingPathComponent("sessions"),
                                               includingPropertiesForKeys: [.fileSizeKey])) ?? []
        let sessions = urls.compactMap { url -> Connection? in
            guard url.pathExtension == "json", let pid = Int32(url.deletingPathExtension().lastPathComponent),
                  pid > 0, kill(pid, 0) == 0,
                  let size = try? url.resourceValues(forKeys: [.fileSizeKey]).fileSize, size < 4096,
                  let bytes = try? Data(contentsOf: url),
                  let item = try? JSONDecoder().decode(Connection.self, from: bytes),
                  item.pid == pid, matches(item) else { return nil }
            return item
        }.sorted { $0.updated > $1.updated }
        let active = sessions.first { $0.activity != "idle" }
        let recent = sessions.first { now >= $0.lastAt && now - $0.lastAt < 1.8 }
        return AccessState(enabled: enabled, paused: fm.fileExists(atPath: paused.path), sessions: sessions,
                           recent: active?.activity ?? recent?.last ?? "")
    }

    enum Failure: Error { case busy, write }

    // Same advisory lock as Gate.locked. Stop takes effect for new requests
    // immediately. Start cannot revive any previous foreground reservation.
    func setEnabled(_ enabled: Bool) throws {
        let fm = FileManager.default
        try fm.createDirectory(at: root, withIntermediateDirectories: true,
                               attributes: [.posixPermissions: 0o700])
        if !enabled { try Data().write(to: disabled, options: .atomic) }
        let fd = open(root.appendingPathComponent("input.lock").path, O_RDWR | O_CREAT | O_NOFOLLOW, 0o600)
        guard fd >= 0 else { throw Failure.write }
        defer { close(fd) }
        guard flock(fd, LOCK_EX | LOCK_NB) == 0 else {
            if !enabled { return }
            throw Failure.busy
        }
        guard ftruncate(fd, 0) == 0 else { throw Failure.write }
        if enabled && !self.enabled { try fm.removeItem(at: disabled) }
    }
}
