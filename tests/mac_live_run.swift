// Background-only, disposable AppKit order form. Record our own content view
// and the real LiveCard. No display capture, keyboard synthesis or real mic.
import AppKit
import Foundation

final class Surface:NSView {override var isFlipped:Bool {true}}
@MainActor final class Lab:NSObject, NSApplicationDelegate {
    var controller:Bool {CommandLine.arguments.count==3 && CommandLine.arguments[1]=="--driver"}
    var root:URL {controller ? URL(fileURLWithPath:CommandLine.arguments[2]) : Bundle.main.bundleURL.deletingLastPathComponent().resolvingSymlinksInPath()}
    var report=NSImageView(), trail=NSTextField()
    var taskTitle=""
    let live=LiveSession(), card=LiveCard(), anchor=NSPanel()
    let canvas=Surface(frame:NSRect(x:0,y:0,width:1040,height:640))
    let window=NSWindow(contentRect:NSRect(x:12,y:60,width:1040,height:640),styleMask:[.titled,.closable,.miniaturizable],backing:.buffered,defer:false)
    let ice=NSColor(srgbRed:1,green:0.75,blue:0.56,alpha:1)
    let gray=NSColor(srgbRed:0.71,green:0.8,blue:0.85,alpha:1)
    let white=NSColor.white
    var fields=[String:NSTextField]()
    var status=NSTextField(), route=NSTextField(), stage=NSTextField(), receipt=NSTextField(), count=NSTextField(), ticker=NSTextField(), request=NSTextField(), cardImage=NSImageView(), state=NSTextField()
    var time=0.0, frame=0, ticks=0, actions=[String](), oldText="", eventLog=[String]()
    var started=ProcessInfo.processInfo.systemUptime
    var timer:Timer?
    var bad=false
    var submitted=0
    var elapsed:Double {ProcessInfo.processInfo.systemUptime-started}
    func log(_ s:String) {
        let entry=String(format:"%.3f",elapsed)+" "+s
        eventLog.append(entry)
        try? eventLog.joined(separator:"\n").write(to:root.appendingPathComponent(controller ? "events.txt":"app.txt"),atomically:true,encoding:.utf8)
    }
    func box(_ rect:NSRect,_ color:NSColor,_ radius:CGFloat=17) {
        let layer=NSView(frame:rect);layer.wantsLayer=true;layer.layer?.backgroundColor=color.cgColor;layer.layer?.cornerRadius=radius
        canvas.addSubview(layer)
    }
    @discardableResult func label(_ s:String,_ x:CGFloat,_ y:CGFloat,_ w:CGFloat,_ size:CGFloat,_ color:NSColor,_ bold:Bool=false,_ h:CGFloat=28)->NSTextField {
        let l=NSTextField(wrappingLabelWithString:s)
        l.font=NSFont.systemFont(ofSize:size,weight:bold ? .semibold:.regular)
        l.textColor=color;l.frame=NSRect(x:x,y:y,width:w,height:h);l.isSelectable=false
        canvas.addSubview(l);return l
    }
    func layout(){
        window.isRestorable=false;window.title="Dispatch Lab";window.ignoresMouseEvents=true;window.isReleasedWhenClosed=false
        window.contentView=canvas
        window.appearance=NSAppearance(named:.darkAqua)
        window.backgroundColor=NSColor(srgbRed:0.075,green:0.046,blue:0.09,alpha:1)
        canvas.wantsLayer=true;canvas.layer?.backgroundColor=window.backgroundColor.cgColor
        box(NSRect(x:24,y:88,width:588,height:452),NSColor(srgbRed:0.13,green:0.093,blue:0.162,alpha:1))
        box(NSRect(x:632,y:88,width:384,height:452),NSColor(srgbRed:0.19,green:0.145,blue:0.23,alpha:1))
        label("PointDesk",30,17,175,26,white,true,40)
        route=label("",197,24,610,18,ice,true)
        ticker=label("",877,25,144,15,gray)
        label("Background Mac app    /    Synthetic test data",31,55,550,13,gray)
        label("Dispatch Lab",48,110,300,24,white,true,35)
        count=label("",365,117,232,14,ice,true)
        for (i,k) in ["Client","City","Boxes","Units","Rate","Batch"].enumerated(){
            let x=48+CGFloat(i%2)*274, y=162+CGFloat(i/2)*60
            label(k,x,y,82,15,gray,true)
            let t=NSTextField(frame:NSRect(x:x+73,y:y-5,width:183,height:31))
            t.placeholderString=k;t.setAccessibilityLabel(k);t.font = .systemFont(ofSize:17)
            t.focusRingType = .none
            fields[k]=t;canvas.addSubview(t)
        }
        let duplicate = FileManager.default.fileExists(atPath:root.appendingPathComponent("ambiguous").path)
        for (i,k) in ["Calculate","Inspect","Pack","Save copy","Mark",duplicate ? "Mark" : "Reset"].enumerated(){
            let b=NSButton(title:k,target:self,action:#selector(press(_:)))
            b.frame=NSRect(x:43+CGFloat(i%3)*181,y:329+CGFloat(i/3)*39,width:177,height:36)
            b.bezelStyle = .rounded;b.setAccessibilityLabel(k);b.font = .systemFont(ofSize:15)
            canvas.addSubview(b)
        }
        receipt=label("Awaiting order",48,420,530,22,white,true,36)
        status=label("No saved copies",48,464,540,15,ice,true,57)
        label("PointDesk Live",657,112,212,19,white,true)
        state=label("",849,116,155,14,ice,true)
        cardImage.imageScaling = .scaleProportionallyUpOrDown
        canvas.addSubview(cardImage)
        stage=label("",32,560,960,14,ice,true)
        request=label("",32,584,990,16,white,false,52)
        card.control={ [weak self] in if self?.live.pendingAction != nil { self?.live.approve() } else { self?.live.interrupt() } }
        card.submit={ [weak self] v in self?.live.submit(v) }
        live.changed={ [weak self] in self?.redraw() }
        window.alphaValue=0.02
        if !controller {window.orderBack(nil)}
        else {
            report.frame=NSRect(x:24,y:88,width:588,height:452)
            report.imageScaling = .scaleAxesIndependently
            canvas.addSubview(report)
            trail=label("",658,159,334,16,white,false,345)
        }
    }
    func values()->[String:String] {fields.mapValues{$0.stringValue}}
    @objc func press(_ b:NSButton) {
        actions.append(b.title)
        log("button "+b.title)
        let v=values()
        let total=(Int(v["Boxes"]!) ?? 0)*(Int(v["Units"]!) ?? 0)
        let cost=total * (Int(v["Rate"]!) ?? 0)
        switch b.title {
        case "Calculate": receipt.stringValue="\(total) units   ·   $\(cost)"
        case "Inspect": status.stringValue=total>0 ? "Checked   /   \(v["Batch"]!)" : "Missing quantity"
        case "Pack": status.stringValue+="   /   Packed"
        case "Save copy":
            let record=["order":v,"units":total,"cost":cost,"steps":actions] as [String:Any]
            if let data=try? JSONSerialization.data(withJSONObject:record,options:.sortedKeys),
               (try? data.write(to:root.appendingPathComponent("order-\(submitted).json"),options:.withoutOverwriting)) != nil {
                submitted+=1;status.stringValue+="   /   Saved #\(submitted)"
                log("saved \(submitted) units=\(total) cost=\(cost)")
            }
        case "Mark": ticks+=1;status.stringValue="Marks received   ·   \(ticks)"
        case "Reset":
            for field in fields.values {field.stringValue=""}
            receipt.stringValue="Awaiting order";status.stringValue="Ready";actions=[]
        default: break
        }
    }
    func snapshot(_ view:NSView)->NSBitmapImageRep? {
        view.layoutSubtreeIfNeeded()
        guard let bitmap=view.bitmapImageRepForCachingDisplay(in:view.bounds) else{return nil}
        view.cacheDisplay(in:view.bounds,to:bitmap)
        return bitmap
    }
    func redraw(){
        card.display(live,near:anchor)
        if let c=card.contentView, let pixels=snapshot(c){
            let img=NSImage(size:c.bounds.size);img.addRepresentation(pixels)
            cardImage.frame=NSRect(x:658,y:154,width:332,height:min(c.bounds.height,365))
            cardImage.image=img
        }
        state.stringValue=live.status
        let text=live.status+" "+live.heard+" | "+live.reply+" "+live.notice
        if text != oldText {oldText=text;log("Live "+text)}
    }
    func capture(){
        if window.isKeyWindow || NSApp.isActive {fail("Fixture became active");return}
        if elapsed>200 {fail("Time limit");return}
        ticker.stringValue=String(format:"REC   %02d:%02d.%d",Int(elapsed)/60,Int(elapsed)%60,Int(elapsed*10)%10)
        count.stringValue="\(fields.values.filter{!$0.stringValue.isEmpty}.count) fields    ·    \(actions.count) button presses"
        if !controller {
            if FileManager.default.fileExists(atPath:root.appendingPathComponent("done").path){NSApp.terminate(nil);return}
            if let bitmap=snapshot(canvas),let cg=bitmap.cgImage {
                let scale=CGFloat(cg.width)/canvas.frame.width
                let crop=CGRect(x:24*scale,y:88*scale,width:588*scale,height:452*scale)
                if let image=cg.cropping(to:crop),let bytes=NSBitmapImageRep(cgImage:image).representation(using:.jpeg,properties:[.compressionFactor:0.94]) {
                    try? bytes.write(to:root.appendingPathComponent("board.jpg"),options:.atomic)
                }
            }
            return
        }
        if let data=try? Data(contentsOf:root.appendingPathComponent("board.jpg")),let img=NSImage(data:data) {report.image=img}
        if let m=try? String(contentsOf:root.appendingPathComponent("activity")){trail.stringValue=m;state.stringValue="MCP tools"}
        guard let bitmap=snapshot(canvas),let data=bitmap.representation(using:.jpeg,properties:[.compressionFactor:0.91]) else {return}
        try? data.write(to:root.appendingPathComponent(String(format:"frames/%09d.jpg",Int(elapsed*1000))))
        frame+=1
    }
    func fail(_ s:String) {
        if bad {return};bad=true;log("FAILED "+s);live.stop();timer?.invalidate()
        try? Data().write(to:root.appendingPathComponent("failed"));NSApp.terminate(nil)
    }
    func sleep(_ ms:UInt64) async {try? await Task.sleep(nanoseconds:ms*1_000_000)}
    func wait(_ condition:()->Bool,limit:Double=28) async throws {
        let start=elapsed
        while !condition() {
            if elapsed-start>limit || bad {throw CocoaError(.userCancelled)}
            await sleep(35)
        }
    }
    func event(_ title:String,_ text:String){
        stage.stringValue=title
        request.stringValue=text
        log("step "+title+" "+text)
    }
    func speak(_ id:String) async throws {
        let data=try Data(contentsOf:root.appendingPathComponent(id+".pcm"))
        let samples=data.withUnsafeBytes{Array($0.bindMemory(to:Int16.self))}+[Int16](repeating:0,count:13200)
        log("audio "+id)
        let from=elapsed
        for offset in stride(from:0,to:samples.count,by:320){
            live.consumeSpeech(Array(samples[offset..<min(offset+320,samples.count)]))
            let wait = Double(offset+320)/16000.0 - (elapsed-from)
            if wait>0 {await sleep(UInt64(wait*1000))}
        }
    }
    func run() async throws {
        let scenario=try String(contentsOf:root.appendingPathComponent("scenario"))
        let tasks=try JSONSerialization.jsonObject(with:Data(scenario.utf8)) as! [[String:String]]
        for task in tasks {
            let kind=task["kind"]!,text=task["text"] ?? "", title=task["label"] ?? kind
            event(title,text)
            switch kind {
            case "start":
                route.stringValue=text
                live.startQuick(withMic:false)
                try await wait({ self.live.accepting || !self.live.notice.isEmpty },limit:6)
                guard live.accepting else {throw CocoaError(.featureUnsupported)}
            case "say":
                try await speak(task["id"]!)
                try await wait({self.live.status != "Hearing" && !self.live.busy})
            case "ask":
                live.submit(text)
                try await wait({!self.live.busy})
            case "run","interrupt":
                guard live.pendingAction != nil else {throw CocoaError(.featureUnsupported)}
                guard let views=card.contentView?.subviews,
                      let plan=views.compactMap({$0 as? NSScrollView}).first,
                      !plan.isHidden, !views.compactMap({$0 as? NSTextField}).contains(where:{
                          !$0.isHidden && $0.frame.intersects(plan.frame)
                      }) else {throw CocoaError(.formatting)}
                log("review\n"+live.review)
                let expected=task["expected"]!.components(separatedBy:"|")
                let actual=live.review.components(separatedBy:"\n").map{$0.split(separator:".",maxSplits:1).last!.trimmingCharacters(in:.whitespaces).lowercased()}
                guard expected==actual else {throw CocoaError(.fileReadCorruptFile)}
                live.approve()
                try await wait({self.live.busy},limit:2)
                if kind=="interrupt" {
                    // Use the target process receipt, not a controller-side counter.
                    try await wait({
                        let log = try? String(contentsOf:self.root.appendingPathComponent("app.txt"))
                        return log?.contains("button Mark") == true
                    },limit:4)
                    try await speak("stop")
                }
                try await wait({!self.live.busy})
            case "end":live.stop()
            case "signal":
                route.stringValue="MCP    ·    Workspace tools"
                try Data().write(to:root.appendingPathComponent(task["id"]!))
                try await wait({FileManager.default.fileExists(atPath:self.root.appendingPathComponent(task["id"]!+"-done").path)})
            case "restore": live.history("select",id:live.sessions.first!["id"] as! String)
            case "new":live.history("new")
            case "delay":break
            default:throw CocoaError(.featureUnsupported)
            }
            await sleep(UInt64(task["ms"] ?? "1050")!)
        }
        log("COMPLETE")
        timer?.invalidate()
        live.stop()
        NSApp.terminate(nil)
    }
    func applicationDidBecomeActive(_ notification:Notification) {if !controller {fail("Fixture became active")}}
    func applicationDidFinishLaunching(_ notification:Notification){
        guard UUID(uuidString:root.lastPathComponent) != nil,controller || Bundle.main.bundleIdentifier=="org.pointdesk.installer-sample."+root.lastPathComponent else {NSApp.terminate(nil);return}
        layout()
        started=ProcessInfo.processInfo.systemUptime
        timer=Timer.scheduledTimer(withTimeInterval:0.10,repeats:true){_ in MainActor.assumeIsolated {self.capture()}}
        if controller { Task {do {try await run()}catch {fail(String(describing:error))}} }
    }
}
@main enum Run {
    @MainActor static func main() {
        let app=NSApplication.shared
        if CommandLine.arguments.contains("--driver"){app.setActivationPolicy(.prohibited)}
        let lab=Lab();app.delegate=lab
        withExtendedLifetime(lab){app.run()}
    }
}
