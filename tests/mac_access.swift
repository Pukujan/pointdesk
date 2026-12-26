import Foundation
import Darwin

@main
struct AccessTest {
    static func main() throws {
        let fm = FileManager.default
        let root = fm.temporaryDirectory.appendingPathComponent(UUID().uuidString)
        defer { try? fm.removeItem(at: root) }
        let gate = Access(root: root)
        precondition(gate.read().caption == "Ready")
        try gate.setEnabled(false)
        precondition(!gate.enabled && gate.read().caption == "Stopped")
        let paused = root.appendingPathComponent("paused")
        try Data().write(to: paused)
        try gate.setEnabled(true)
        precondition(gate.enabled && gate.read().caption == "View only")
        try fm.removeItem(at: paused)
        let lock = root.appendingPathComponent("input.lock")
        try Data("reservation".utf8).write(to: lock)
        let fd = open(lock.path, O_RDWR)
        precondition(fd >= 0 && flock(fd, LOCK_EX | LOCK_NB) == 0)
        try gate.setEnabled(false)
        precondition(!gate.enabled)
        do {
            try gate.setEnabled(true)
            fatalError("Should not restart while busy")
        } catch Access.Failure.busy {}
        precondition(!gate.enabled)
        close(fd)
        try gate.setEnabled(true)
        let contents = try Data(contentsOf: lock)
        precondition(gate.enabled && contents.isEmpty)
        let folder = root.appendingPathComponent("sessions")
        try fm.createDirectory(at: folder, withIntermediateDirectories: true)
        let session = Connection(pid: getpid(), client: "codex-cli", mode: "workspace", activity: "idle",
                                 updated: Date().timeIntervalSince1970, last: "capture", lastAt: 42)
        for name in ["\(getpid()).json", "9999999.json", "0.json", "bad.json"] {
            try JSONEncoder().encode(session).write(to: folder.appendingPathComponent(name))
        }
        let current = gate.read(now: 43)
        precondition(current.sessions.count == 1 && current.sessions.first?.name == "Codex")
        precondition(current.caption == "Snapshot")
        precondition(gate.read(now: 44).caption == "On · 1")
        try gate.setEnabled(false)
        precondition(gate.read(now: 43).caption == "Stopped")
        print("PASS: start, stop, independent pause, reservation reset, busy stop and connection status")
    }
}
