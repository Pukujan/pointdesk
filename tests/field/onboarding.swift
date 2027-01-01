// Run from a throwaway application bundle via onboarding.py. No real capture,
// microphone, system permission flow, user web views or global input.
import AppKit
import WebKit
import CoreImage
import VideoToolbox

private final class GeneratedSpeech: LiveAudioInput {
    var feed: (([Int16])->Void)?
    func start(_ push:@escaping ([Int16])->Void) throws { feed=push }
    func stop() {feed=nil}
}
private struct Failure: Error {let label:String}
private final class FrameClock: @unchecked Sendable {var time:Double=0}

@main @MainActor enum FieldOnboarding {
    static let root=Bundle.main.bundleURL.deletingLastPathComponent()
    static let fm=FileManager.default
    static let args=CommandLine.arguments
    static func check(_ condition:Bool,_ label:String)throws{
        if !condition {throw Failure(label:label)}
    }
    static func wait(_ label:String, _ ok:()async throws->Bool) async throws{
        let end=ProcessInfo.processInfo.systemUptime+40
        while ProcessInfo.processInfo.systemUptime<end {
            try check(Access.shared.enabled && !NSApp.isActive,"access")
            if try await ok(){return}
            try await Task.sleep(nanoseconds:40_000_000)
        }
        throw Failure(label:label)
    }
    // Write samples into the very same video encoder, history and replay
    // socket that the recorder uses. Images have no personal pixels.
    static func movie(_ store:ReplayStore, reverse:Bool)throws{
        let encoder=try ReplayMedia.encoder(width:384,height:256)
        defer{VTCompressionSessionInvalidate(encoder)}
        for i in 0..<16 {
            let red=(i<8) != reverse
            let url=root.appendingPathComponent(red ? "motion-red.jpg":"motion-green.jpg")
            let source=CIImage(contentsOf:url)!
            var pixels:CVPixelBuffer?
            try check(CVPixelBufferCreate(nil,384,256,kCVPixelFormatType_32BGRA,
             [kCVPixelBufferIOSurfacePropertiesKey:[:]] as CFDictionary,&pixels)==kCVReturnSuccess,"pixels")
            ReplayMedia.context.render(source,to:pixels!)
            try ReplayMedia.encode(pixels!,at:Double(i)/4,in:encoder){ packet in
                if let packet {store.append(packet)}
            }
        }
        VTCompressionSessionCompleteFrames(encoder,untilPresentationTimeStamp:.invalid)
    }
    static func trial(_ i:Int,_ preset:String,_ pcm:[Int16], _ results:inout [String:Any])async throws{
        let location=root.appendingPathComponent("profile-\(i)")
        try String(i).write(to:root.appendingPathComponent("profile-index"),atomically:true,encoding:.utf8)
        var panel:SetupPanel?,ok=0,starts=0
        let mic=GeneratedSpeech(),s=Setup(show:{panel=$0})
        let live=LiveSession(requestMic:{true},createMic:{mic})
        let anchor=FloatingPanel(), card=LiveCard()
        let pill=anchor.pill,buttons=pill.subviews.compactMap{$0 as? NSButton}
        s.onFinish={if $0=="quick"{ok+=1}}
        s.onStart={starts+=1;live.startQuick(withMic:$0)}
        card.submit={live.submit($0)}
        pill.onLive={if live.active{live.stop()}else{s.requestQuick(withMic:true,state:AssistantState(directory:location))}}
        defer {live.stop();s.dismiss();live.changed=nil;card.submit=nil;pill.onLive=nil}
        try check(!AssistantState(directory:location).hasAccounts,"fresh")
        s.present(.welcome)
        guard let w=panel?.contentView as? WKWebView else {throw Failure(label:"webview")}
        func page(_ label:String)async throws{
            try await wait(label){
                let title=try? await w.evaluateJavaScript("document.querySelector('h1')?.textContent")
                if title as? String==label{return true}
                if (try? await w.evaluateJavaScript("!!document.getElementById('problem')")) as? Bool == true {
                    throw Failure(label:"setup feedback")
                }
                return false
            }
            try check(panel?.isVisible==false,"private onboarding")
        }
        func js(_ code:String)async throws{_=try await w.evaluateJavaScript(code+";void 0")}
        let next="document.getElementById('next').click()"
        try await page("Your Mac, by voice")
        try await wait("model list"){(try? await w.evaluateJavaScript("ready && info.presets.length>=2")) as? Bool == true}
        try await js(next);try await page("How will you use PointDesk?")
        try await js(next);try await page("Choose your AI")
        try await js("document.querySelectorAll('.option')[1].click();"+next)
        try await page("Connect an API")
        try await js("const choice=document.querySelector('select'); choice.value='\(preset)'; choice.dispatchEvent(new Event('change'))")
        try check(try await w.evaluateJavaScript("document.querySelector('select').value") as? String==preset,"preset")
        try await js(next)
        try await page("What can PointDesk do?")
        results["connection"]=true
        try check(try await w.evaluateJavaScript("document.querySelectorAll('input[type=checkbox]:checked').length") as? Int==2,"defaults")
        try check(try await w.evaluateJavaScript("document.querySelectorAll('.privacyLinks button').length") as? Int==3,"privacy links")
        try await js(next)
        try await page("Ready for a quick task")
        try await js(next);try await wait("close"){!s.isPresented}
        try check(ok==1 && starts==0 && AssistantState(directory:location).hasDefault,"save")
        results["onboarding"]=true
        let access=Access(root:URL(fileURLWithPath:args[2],isDirectory:true).appendingPathComponent(".pointdesk"))
        let clock=FrameClock(),reverse=i%2==1
        let store=try ReplayStore(access:access,microphone:false,clock:{clock.time})
        let bridge=ReplayBridge(store)
        defer{bridge.stop();store.clear()}
        try bridge.open()
        func startRecording()throws{
            store.resume()
            try movie(store,reverse:reverse)
            clock.time=4
        }
        if reverse {try startRecording()}
        live.changed={
            pill.update(AccessState(enabled:true,paused:false,sessions:[]),drawing:false,duration:0,liveStatus:live.status,replay:.recording,seconds:4)
            card.display(live,near:anchor)
        }
        buttons[2].performClick(nil)
        try await wait("waveform"){live.micOn && live.accepting}
        try check(starts==1 && mic.feed != nil && !s.isPresented,"saved waveform")
        if !reverse {try startRecording()}
        results["listening"]=true
        // Feed the real recognizer generated PCM in 20 ms blocks at accelerated timing.
        for at in stride(from:0,to:pcm.count,by:320){
            mic.feed?(Array(pcm[at..<min(at+320,pcm.count)]))
        }
        try await wait("speech"){(!live.busy && !live.heard.isEmpty && !live.reply.isEmpty) || !live.notice.isEmpty}
        results["transcribed"]=live.heard.lowercased().contains("video")
        let colors=live.reply.lowercased().components(separatedBy:CharacterSet.letters.inverted).filter{["red","green"].contains($0)}
        results["ordered"]=colors.first==(reverse ? "green":"red") && colors.dropFirst().contains(reverse ? "red":"green")
        try check(live.notice.isEmpty && !live.busy && live.pendingAction==nil,"replay answer")
        store.pause(finish:true)
        let n=21+i, m=3
        let q="What is \(n) times \(m)? Only the integer."
        guard let entry=card.contentView?.subviews.compactMap({$0 as? NSTextField}).first(where:{$0.isEditable}) else {throw Failure(label:"editor")}
        entry.stringValue=q
        try check(entry.sendAction(entry.action,to:entry.target),"submit")
        try await wait("keyboard"){(!live.busy && live.heard==q && !live.reply.isEmpty) || !live.notice.isEmpty}
        results["typed"]=live.reply.components(separatedBy:CharacterSet.decimalDigits.inverted).contains(String(n*m))
        try check(entry.stringValue.isEmpty && !anchor.isVisible && !card.isVisible && !NSApp.isActive && live.micOn && live.notice.isEmpty,"private control")
        buttons[2].performClick(nil)
        try check(!live.active && mic.feed==nil && !s.isPresented,"stop")
        results["released"]=true
        results["verified"]=["connection","onboarding","listening","transcribed","ordered","typed","released"].allSatisfy{results[$0] as? Bool==true}
    }
    static func main()async throws{
        let app=NSApplication.shared
        app.setActivationPolicy(.prohibited)
        precondition(Bundle.main.bundleIdentifier=="local.pointdesk.test.batch" && args.count==5)
        let preset=args[1]
        precondition(["nano","flash"].contains(preset) && args[2].hasPrefix("/tmp/pd-test-"))
        let bytes=try Data(contentsOf:root.appendingPathComponent("motion.pcm"))
        let pcm=bytes.withUnsafeBytes{Array($0.bindMemory(to:Int16.self))}+[Int16](repeating:0,count:16000)
        var consecutive=0
        for i in Int(args[3])!..<Int(args[4])! {
            guard Access.shared.enabled && !fm.fileExists(atPath:root.appendingPathComponent("stop").path) else{break}
            var report:[String:Any]=["index":i,"preset":preset,"started":Int(Date().timeIntervalSince1970*1000),"verified":false]
            do {try await trial(i,preset,pcm,&report);consecutive=0}
            catch let e as Failure {report["error"]=e.label;consecutive+=1}
            catch {report["error"]="runtime";consecutive+=1}
            report["ended"]=Int(Date().timeIntervalSince1970*1000)
            let data=try JSONSerialization.data(withJSONObject:report)
            print(String(data:data,encoding:.utf8)!);fflush(stdout)
            if consecutive>=2 || !Access.shared.enabled{break}
        }
    }
}
