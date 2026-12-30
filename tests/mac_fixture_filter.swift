// Only linked into the temporary test helper. The production display filter
// is compiled out of this build. Never fall back if the fixture disappears.
import AppKit
import ScreenCaptureKit

func sampleFilter(_ content: SCShareableContent, display: SCDisplay) throws -> SCContentFilter {
    let root = URL(fileURLWithPath: FileManager.default.currentDirectoryPath).resolvingSymlinksInPath()
    let token = root.lastPathComponent
    let id = "org.pointdesk.installer-sample." + token
    let apps = NSRunningApplication.runningApplications(withBundleIdentifier: id)
    guard UUID(uuidString: token) != nil, apps.count == 1, let sample = apps.first,
          sample.bundleURL?.resolvingSymlinksInPath().path == root.appendingPathComponent("Sample.app").path,
          !sample.isActive else { throw SnapshotError("Fixture unavailable.") }
    let windows = content.windows.filter {
        $0.owningApplication?.processID == sample.processIdentifier &&
        $0.title == "PointDesk " + token.prefix(8) && $0.windowLayer == 0
    }
    guard windows.count == 1 else { throw SnapshotError("No unique fixture window.") }
    return SCContentFilter(display: display, including: windows)
}
