// Background target. Changes to real AppKit controls produce an independent
// receipt. No global event injection or display capture.
import AppKit
final class ReceiptWindow: NSWindow {
    override func constrainFrameRect(_ frameRect: NSRect, to screen: NSScreen?) -> NSRect { frameRect }
}
@MainActor final class Fields:NSObject,NSApplicationDelegate {
    let root = Bundle.main.bundleURL.deletingLastPathComponent()
    let window=ReceiptWindow(contentRect:NSRect(x:12,y:45,width:440,height:245),styleMask:[.titled,.closable],backing:.buffered,defer:false)
    let box=NSTextField(), units=NSTextField(), answer=NSTextField(labelWithString:"Awaiting calculation")
    var count=0, timer:Timer?
    func finish() { NSApp.terminate(nil) }
    func applicationDidBecomeActive(_ note:Notification) {
        try? Data().write(to:root.appendingPathComponent("focus-lost"))
        finish()
    }
    func applicationDidFinishLaunching(_ note:Notification) {
        guard UUID(uuidString:root.lastPathComponent) != nil, Bundle.main.bundleIdentifier=="org.pointdesk.installer-sample."+root.lastPathComponent else { finish();return }
        window.title="Dispatch Lab"
        window.isRestorable=false; window.ignoresMouseEvents=true
        window.appearance=NSAppearance(named:.darkAqua)
        window.backgroundColor=NSColor(srgbRed:0.125,green:0.076,blue:0.165,alpha:1)
        let c=window.contentView!
        for (i,k) in ["Boxes","Units"].enumerated(){
            let input=[box,units][i]
            let x=CGFloat(26+205*i)
            let label=NSTextField(labelWithString:k)
            label.frame=NSRect(x:x,y:192,width:155,height:26)
            input.setAccessibilityLabel(k)
            input.frame=NSRect(x:x,y:155,width:176,height:34)
            input.font = .systemFont(ofSize:20)
            c.addSubview(label);c.addSubview(input)
        }
        let press=NSButton(title:"Calculate",target:self,action:#selector(calc))
        press.frame=NSRect(x:20,y:99,width:195,height:40)
        press.setAccessibilityLabel("Calculate");c.addSubview(press)
        answer.frame=NSRect(x:26,y:25,width:393,height:56)
        answer.font = .systemFont(ofSize:23,weight:.semibold)
        answer.textColor=NSColor(srgbRed:1,green:0.76,blue:0.52,alpha:1)
        c.addSubview(answer)
        // Keep a standard, opaque window entirely outside all displays.
        // Lowering opacity also fades ScreenCaptureKit's window image.
        let right=NSScreen.screens.map { $0.frame.maxX }.max() ?? 0
        window.setFrameOrigin(NSPoint(x:right+256,y:45))
        guard window.frame.minX>right else { finish();return }
        window.orderBack(nil)
        try? Data().write(to:root.appendingPathComponent("ready"))
        timer=Timer.scheduledTimer(withTimeInterval:0.75,repeats:true){_ in
           MainActor.assumeIsolated {
             if FileManager.default.fileExists(atPath:self.root.appendingPathComponent("done").path){self.finish()}
           }
        }
    }
    @objc func calc(){
        let a=box.stringValue,b=units.stringValue
        let product=(Int(a) ?? -1)*(Int(b) ?? -1)
        count+=1
        answer.stringValue="\(a) × \(b) = \(product)   ·   #\(count)"
        let receipt:[String:Any]=["count":count,"a":a,"b":b,"product":product,"active":NSApp.isActive,"time":Date().timeIntervalSince1970]
        let data=try! JSONSerialization.data(withJSONObject:receipt)
        try! data.write(to:root.appendingPathComponent("receipt.json"),options:.atomic)
        if count<8 || count%100==0 || window.title=="Dispatch Studio" {
            let view=window.contentView!
            view.layoutSubtreeIfNeeded()
            if let rep=view.bitmapImageRepForCachingDisplay(in:view.bounds){
              view.cacheDisplay(in:view.bounds,to:rep)
              try? rep.representation(using:.png,properties:[:])?.write(to:root.appendingPathComponent("receipt-\(count).png"))
            }
        }
    }
}
@main enum Target {
 @MainActor static func main() throws {
    let app=NSApplication.shared
    if CommandLine.arguments.count==1 {
        let delegate=Fields()
        app.delegate=delegate
        withExtendedLifetime(delegate){app.run()}
        return
    }
    app.setActivationPolicy(.prohibited)
    let root=URL(fileURLWithPath:CommandLine.arguments[1],isDirectory:true)
    let url=root.appendingPathComponent("Dispatch Lab.app")
    guard UUID(uuidString:root.lastPathComponent) != nil,Bundle(url:url)?.bundleIdentifier=="org.pointdesk.installer-sample."+root.lastPathComponent else {exit(5)}
    let config=NSWorkspace.OpenConfiguration()
    config.activates=false;config.addsToRecentItems=false;config.promptsUserIfNeeded=false
    config.createsNewApplicationInstance=true;config.allowsRunningApplicationSubstitution=false
    var launched:NSRunningApplication?
    NSWorkspace.shared.openApplication(at:url,configuration:config) { a,_ in
        guard let a,a.bundleURL?.resolvingSymlinksInPath().path==url.resolvingSymlinksInPath().path else{exit(6)}
        launched=a
    }
    let end=ProcessInfo.processInfo.systemUptime+5400
    while ProcessInfo.processInfo.systemUptime<end {
        RunLoop.main.run(until:Date(timeIntervalSinceNow:0.1))
        if let a=launched {
            if a.isTerminated {return}
            if a.isActive {a.terminate();exit(8)}
        }
    }
    launched?.terminate()
 }
}
