// Test encoding in isolation. No events are posted to the session.
import AppKit

@main enum QuickKeysTest {
    static func main() throws {
        let cases: [(String, CGKeyCode, CGEventFlags)] = [
            ("Return", 36, []), ("enter", 36, []), ("F12", 111, []),
            ("Command + Shift + T", 17, [.maskCommand, .maskShift]),
            ("Option+ArrowLeft", 123, [.maskAlternate]),
            ("Cmd++", 24, [.maskCommand, .maskShift]),
            ("ctrl+tab", 48, [.maskControl])
        ]
        for (name, key, flags) in cases {
            let actual = try QuickInput.chord(name)
            precondition(actual.0 == key && actual.1 == flags)
        }
        for invalid in ["", "oops+q", "cmd+missing"] {
            precondition((try? QuickInput.chord(invalid)) == nil)
        }
        print("Passed keyboard encoding")
    }
}
