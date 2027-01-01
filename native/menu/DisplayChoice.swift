import AppKit
import ScreenCaptureKit

// Keep the picker registered while the user-selected screen is shared.
// A fresh instance per request keeps a delayed dismissal out of a new session.
@MainActor
final class DisplayChoice: NSObject, SCContentSharingPickerObserver {
    private var pending: CheckedContinuation<SCContentFilter, Error>?
    private var registered = false

    func choose() async throws -> SCContentFilter {
        try await withCheckedThrowingContinuation { callback in
            pending = callback
            let picker = SCContentSharingPicker.shared
            var config = SCContentSharingPickerConfiguration()
            config.allowedPickerModes = .singleDisplay
            config.allowsChangingSelectedContent = false
            picker.defaultConfiguration = config
            picker.add(self)
            registered = true
            picker.isActive = true
            picker.present(using: .display)
        }
    }

    func close() {
        if registered {
            let picker = SCContentSharingPicker.shared
            picker.remove(self)
            picker.isActive = false
            registered = false
        }
        pending?.resume(throwing: CancellationError())
        pending = nil
    }

    nonisolated func contentSharingPicker(_ picker: SCContentSharingPicker, didCancelFor stream: SCStream?) {
        guard stream == nil else { return }
        Task { @MainActor in if self.pending != nil { self.close() } }
    }

    nonisolated func contentSharingPicker(_ picker: SCContentSharingPicker, didUpdateWith filter: SCContentFilter,
                                         for stream: SCStream?) {
        guard stream == nil else { return }
        Task { @MainActor in
            self.pending?.resume(returning: filter)
            self.pending = nil
        }
    }

    nonisolated func contentSharingPickerStartDidFailWithError(_ error: Error) {
        Task { @MainActor in
            self.pending?.resume(throwing: error)
            self.pending = nil
        }
    }
}
