import AppKit
import Carbon.HIToolbox

// Carbon registers the specific shortcuts without an event tap or keystroke monitor.
@MainActor
final class Shortcuts {
    private var pen: EventHotKeyRef?
    private var escape: EventHotKeyRef?
    private var handler: EventHandlerRef?
    private let signature: OSType = 0x5044534B  // PDSK
    private let action: (Bool) -> Void
    var penReady: Bool { pen != nil }
    var escapeReady: Bool { escape != nil }

    init(_ action: @escaping (Bool) -> Void) {
        self.action = action
        var type = EventTypeSpec(eventClass: OSType(kEventClassKeyboard), eventKind: UInt32(kEventHotKeyPressed))
        let callback: EventHandlerUPP = { _, event, context in
            guard let context, let event else { return OSStatus(eventNotHandledErr) }
            var key = EventHotKeyID()
            let status = GetEventParameter(event, EventParamName(kEventParamDirectObject),
                                            EventParamType(typeEventHotKeyID), nil,
                                            MemoryLayout<EventHotKeyID>.size, nil, &key)
            guard status == noErr else { return status }
            return MainActor.assumeIsolated {
                let receiver = Unmanaged<Shortcuts>.fromOpaque(context).takeUnretainedValue()
                guard key.signature == receiver.signature else { return OSStatus(eventNotHandledErr) }
                receiver.action(key.id == 2)
                return noErr
            }
        }
        if InstallEventHandler(GetApplicationEventTarget(), callback, 1, &type,
                               Unmanaged.passUnretained(self).toOpaque(), &handler) == noErr {
            RegisterEventHotKey(UInt32(kVK_ANSI_D), UInt32(controlKey | optionKey),
                                EventHotKeyID(signature: signature, id: 1), GetApplicationEventTarget(), 0, &pen)
        }
    }

    func drawing(_ enabled: Bool) {
        if enabled && escape == nil && handler != nil {
            RegisterEventHotKey(UInt32(kVK_Escape), 0, EventHotKeyID(signature: signature, id: 2),
                                GetApplicationEventTarget(), 0, &escape)
        } else if !enabled, let escape {
            UnregisterEventHotKey(escape)
            self.escape = nil
        }
    }

    func stop() {
        drawing(false)
        if let pen { UnregisterEventHotKey(pen) }
        if let handler { RemoveEventHandler(handler) }
    }
}
