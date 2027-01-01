import Foundation
import Darwin

// Record milestones in the companion, where ScreenCaptureKit actually runs.
// Never serialize an NSError, frame, window, display ID, or microphone data.
final class ReplayTrace: @unchecked Sendable {
    enum Stage: String {
        case start, display, displayMissing, accessDenied, displayError, picker, microphone, bridge
        case encoder, streamStart, streamReady, streamError, firstFrame, timeout, failed
        case recording, pause, review, discard, cancelled, checkPassed, checkFailed
    }
    private let start = ProcessInfo.processInfo.systemUptime
    private let id = UUID().uuidString
    private let folder: URL
    private let mic, manual, diagnostic: Bool
    private let lock = NSLock()
    private var count = 0
    private var bytes = 0

    init(root: URL, mic: Bool, manual: Bool, diagnostic: Bool) {
        folder = root.appendingPathComponent("timings")
        self.mic = mic
        self.manual = manual
        self.diagnostic = diagnostic
    }

    var frames: Int { lock.withLock { count } }

    func stored(_ size: Int) {
        lock.withLock {
            count += 1
            bytes += size
            if count == 1 { write(.firstFrame, nil) }
        }
    }

    func event(_ stage: Stage, code: Int? = nil) {
        lock.withLock { write(stage, code) }
    }

    private func write(_ stage: Stage, _ code: Int?) {
        var info = stat()
        guard lstat(folder.path, &info) == 0, info.st_uid == geteuid(),
              info.st_mode & S_IFMT == S_IFDIR, info.st_mode & 0o077 == 0,
              lstat(folder.appendingPathComponent("enabled").path, &info) == 0,
              info.st_mode & S_IFMT == S_IFREG, info.st_uid == geteuid() else { return }
        var row: [String: Any] = [
            "at": ISO8601DateFormatter().string(from: Date()),
            "version": Bundle.main.object(forInfoDictionaryKey: "CFBundleShortVersionString") as? String ?? "dev",
            "run": id, "stage": stage.rawValue, "eval_id": "pointdesk",
            "scope": manual ? "picker" : "display", "microphone": mic, "diagnostic": diagnostic,
            "elapsed_ms": Int((ProcessInfo.processInfo.systemUptime - start) * 1000),
            "frames": count, "encoded_bytes": bytes
        ]
        if let code { row["code"] = code }
        guard var line = try? JSONSerialization.data(withJSONObject: row) else { return }
        line.append(10)
        let path = folder.appendingPathComponent("recording.jsonl").path
        for _ in 0..<2 {
            let fd = open(path, O_WRONLY | O_CREAT | O_APPEND | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK, 0o600)
            guard fd >= 0 else { return }
            defer { close(fd) }
            guard fstat(fd, &info) == 0, info.st_uid == geteuid(), info.st_nlink == 1,
                  info.st_mode & S_IFMT == S_IFREG, info.st_mode & 0o077 == 0 else { return }
            if info.st_size + off_t(line.count) > 256 * 1024 {
                guard rename(path, path + ".1") == 0 else { return }
                continue
            }
            _ = line.withUnsafeBytes { Darwin.write(fd, $0.baseAddress, $0.count) }
            return
        }
    }
}
